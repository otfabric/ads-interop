# SPDX-License-Identifier: MIT
"""The scenarios of docs/TRANSACTIONS.md, for scripts/selftest.py.

A client of the matrix makes each call with its own library, and the server
decides with its own code. What they have to agree on is computed here: the
values and their digest, with the encoder of fixture.py, and the answers.
"""

import hashlib
import json
import os
import time
from pathlib import Path

import fixture

ROOT = Path(__file__).resolve().parent.parent
DOC, TYPES = fixture.load(ROOT / "fixtures/transactions/fixture.json")
BLOCK = "Main.recipe"
SCHEMA = list(bytes.fromhex(next(t for t in DOC["types"] if t["name"] == "FB_Recipe")["program"]["schema"]))
ZERO = [0] * 16
START = next(s["value"] for s in DOC["symbols"] if s["name"] == "Main.active")

PENDING, APPLIED, REJECTED, CANCELLED = 1, 2, 3, 4
REVISION, VALUES, RESTART = 1, 2, 3
RECORD, NO_RECORD, OTHER_IDENTITY, GENERATION, NO_GENERATION, VERSION, SCHEMA_, CLOSING, FULL = range(1, 10)
ONLINE_CHANGE, RESTART_WITH, RESTART_WITHOUT, RESTART_NO_GENERATION, END_GENERATION, LOSE_ANSWER = range(1, 7)
FAULTS = range(1, 9)
ACCESS_DENIED = 0x723


class Failed(Exception):
    """An answer that is not the expected one."""


def recipe(speed):
    return {"enabled": True, "speed": speed, "ratio": speed / 8, "name": "R%d é" % speed}


def digest(values):
    return hashlib.sha256(fixture.encode(TYPES, "ST_Recipe", values)).digest()


class Bench:
    """One client and one server. run(operation, *flags) gives the exit status and the document."""

    def __init__(self, run, denied=ACCESS_DENIED):
        self.run = run
        self.denied = denied  # the ADS error for a write to what the program has; another one is a known difference

    def ok(self, operation, *flags):
        status, doc = self.run(operation, *flags)
        if status:
            raise Failed("%s %s: exit %d: %s" % (operation, " ".join(flags)[:120], status, doc.get("error")))
        return doc["result"]

    def write(self, name, typ, value):
        self.ok("write", "--symbol", "Test." + name, "--data", fixture.encode(TYPES, typ, value).hex())

    def hold(self, on):
        self.write("hold", "BOOL", on)

    def command(self, number):
        self.write("command", "UDINT", number)

    def fault(self, number):
        self.write("fault", "UDINT", number)

    def read(self, name, typ):
        data = self.ok("read", "--symbol", name, "--length", str(fixture.layout(TYPES, typ)[0]))["data"]
        return bytes.fromhex(data)

    def revision(self):
        return [int.from_bytes(self.read("TwinCAT_SystemInfoVarList._AppInfo." + n, "UDINT"), "little") for n in ("OnlineChangeCnt", "AppTimestamp")]

    def call(self, method, **arguments):
        r = self.ok("call", "--symbol", BLOCK, "--method", method, "--arguments", json.dumps(arguments, ensure_ascii=False))
        if r["outputs"]:
            raise Failed("%s has outputs: %s" % (method, r["outputs"]))
        return r["returnValue"]

    def describe(self):
        return self.call("Describe")

    def prepare(self, values, **other):
        """An identity as a client makes it before it submits."""
        changes, timestamp = self.revision()
        return {"version": 0, "schema": SCHEMA, "generation": self.describe()["generation"], "id": list(os.urandom(16)),
                "onlineChanges": changes, "timestamp": timestamp, "digest": list(digest(values)), **other}

    def ask(self, method, identity, answer, state=0, reason=0, flags=0, of=None, **more):
        """Calls Submit, Status or Cancel, and compares every member of the answer."""
        got = self.call(method, identity=identity, **more)
        none = {k: [0] * len(v) if isinstance(v, list) else 0 for k, v in identity.items()}
        want = {"answer": [answer], "state": [state], "reason": [reason], "flags": [flags], "reserved": 0,
                "identity": (of or identity) if state else none}
        if got != want:
            raise Failed("%s: want %s, got %s" % (method, json.dumps(want), json.dumps(got)))

    def submit(self, identity, values, *want, **kw):
        self.ask("Submit", identity, *want, values=values, **kw)

    def settle(self, identity, *want):
        """Asks for the status until the program has decided."""
        for _ in range(20):
            got = self.call("Status", identity=identity)
            if got["state"] != [PENDING]:
                break
            time.sleep(0.05)
        self.ask("Status", identity, RECORD, *want)

    def next_generation(self, identity):
        for _ in range(20):
            if self.describe()["generation"] != identity["generation"]:
                return
            time.sleep(0.05)
        raise Failed("the generation does not end")

    def log(self, submits, applied):
        raw = self.read("Main.log", "ST_Log")
        got = [int.from_bytes(raw[i:i + 4], "little") for i in (0, 4)]
        if got != [submits, applied]:
            raise Failed("submits and applications are %s, not %s" % (got, [submits, applied]))
        return raw

    def active(self, values):
        got, want = self.read("Main.active", "ST_Recipe"), fixture.encode(TYPES, "ST_Recipe", values)
        if got != want:
            raise Failed("the variables are %s, not %s" % (got.hex(), want.hex()))

    def apply(self, speed):
        values = recipe(speed)
        i = self.prepare(values)
        self.submit(i, values, RECORD, PENDING)
        self.settle(i, APPLIED)
        self.active(values)
        return i, values


def applied(b):
    i, values = b.apply(100)
    b.log(1, 1)
    d = b.describe()
    if (d["records"], d["freeForSubmit"], d["freeForCancel"], d["flags"]) != (8, 5, 7, 0):
        raise Failed("the description is %s" % d)


def digest_of_sent_bytes(b):
    """The server hashes what arrived: neither client nor harness tells it."""
    i, values = b.apply(101)
    raw = b.log(1, 1)
    if raw[8:100] != fixture.encode(TYPES, "ST_TransactionIdentity", i):
        raise Failed("another identity arrived: %s" % raw[8:100].hex())
    if raw[100:] != digest(values) or raw[68:100] != digest(values):
        raise Failed("the values that arrived have the digest %s, the identity %s" % (raw[100:].hex(), raw[68:100].hex()))


def rejected(b):
    """Only one of four values is not acceptable: none is assigned."""
    b.apply(100)
    for speed in (1001, -1):
        values = recipe(speed)
        i = b.prepare(values)
        b.submit(i, values, RECORD, PENDING)
        b.settle(i, REJECTED, VALUES)
        b.ask("Cancel", i, RECORD, REJECTED, VALUES)  # final
        b.active(recipe(100))
    b.log(3, 1)


def duplicate(b):
    i, values = b.apply(100)
    b.apply(200)
    b.submit(i, values, RECORD, APPLIED)  # it would set the first values again
    b.active(recipe(200))
    b.ask("Cancel", i, RECORD, APPLIED)
    b.log(3, 2)
    for change in ({"digest": list(digest(recipe(300)))}, {"timestamp": 1}, {"onlineChanges": 9}, {"schema": ZERO}, {"version": 1}):
        other = {**i, **change}
        b.submit(other, recipe(300), OTHER_IDENTITY, APPLIED, of=i)
        b.ask("Status", other, OTHER_IDENTITY, APPLIED, of=i)
        b.ask("Cancel", other, OTHER_IDENTITY, APPLIED, of=i)
    b.active(recipe(200))


def refused(b):
    """A refusal makes no record, so the same identifier is free afterwards."""
    values = recipe(100)
    i = b.prepare(values)
    b.submit({**i, "version": 1}, values, VERSION)
    b.submit({**i, "schema": ZERO}, values, SCHEMA_)
    b.submit({**i, "generation": list(os.urandom(16))}, values, GENERATION)
    b.ask("Status", i, NO_RECORD)
    b.submit(i, values, RECORD, PENDING)
    b.settle(i, APPLIED)


def answers_without_a_record(b):
    """Which answer comes first is part of the contract."""
    values = recipe(100)
    i, unsent = b.prepare(values), b.prepare(values)
    b.ask("Status", i, NO_RECORD)
    b.submit(i, values, RECORD, PENDING)
    b.settle(i, APPLIED)
    b.hold(True)
    b.command(END_GENERATION)
    b.ask("Status", i, RECORD, APPLIED)
    b.submit(i, values, RECORD, APPLIED)
    b.ask("Status", unsent, NO_RECORD)
    obsolete = {**unsent, "onlineChanges": unsent["onlineChanges"] + 1}
    b.submit(obsolete, values, CLOSING)  # and no record that is rejected
    b.submit({**obsolete, "schema": ZERO}, values, SCHEMA_)
    b.submit({**obsolete, "schema": ZERO, "version": 1}, values, VERSION)
    b.ask("Status", obsolete, NO_RECORD)
    b.hold(False)
    b.next_generation(i)
    b.ask("Status", i, RECORD, APPLIED)
    b.ask("Status", unsent, GENERATION)  # a Submit for it is refused from now on
    b.submit(unsent, values, GENERATION)
    b.command(RESTART_NO_GENERATION)
    for identity in (i, unsent):
        b.ask("Status", identity, NO_GENERATION)


def protected(b):
    """Ordinary writes change only the three controls: the rest is what the program did."""
    b.apply(100)
    for symbol in fixture.symbols(DOC, TYPES):
        if symbol["name"].startswith("Test."):
            continue
        before = b.read(symbol["name"], symbol["type"])
        parts = [(symbol["name"], symbol["type"], symbol["indexOffset"])]
        for path, typ, offset in parts:  # it grows: the members, and theirs
            data = ("--data", "ff" * fixture.layout(TYPES, typ)[0])
            address = ("--index-group", str(symbol["indexGroup"]), "--index-offset", str(offset))
            for operation, where in (("write", ("--symbol", path)), ("write-raw", address)):
                status, doc = b.run(operation, *where, *data)
                # The package refuses some addresses itself, with an error of its own.
                if status != 1 or (doc["error"]["adsError"] != b.denied and (operation == "write" or path in ("Main.active", "Main.log"))):
                    raise Failed("%s of %s: exit %d: %s" % (operation, path, status, doc))
            if path.startswith("Main.") and typ.startswith("ST_"):
                end = 0
                for m in TYPES[typ]["members"]:
                    size, align = fixture.layout(TYPES, m["type"])
                    end = -(-end // align) * align
                    parts.append((path + "." + m["name"], m["type"], offset + end))
                    end += size
        if b.read(symbol["name"], symbol["type"]) != before:
            raise Failed("%s changed" % symbol["name"])
    b.active(recipe(100))
    b.log(1, 1)


def lost_answer(b):
    values = recipe(100)
    i = b.prepare(values)
    b.command(LOSE_ANSWER)
    status, doc = b.run("call", "--symbol", BLOCK, "--method", "Submit", "--arguments",
                        json.dumps({"identity": i, "values": values}, ensure_ascii=False), "--timeout-ms", "1500")
    if status != 4:
        raise Failed("want a timeout, got exit %d: %s" % (status, doc))
    stored = json.loads(json.dumps(i))
    b.settle(stored, APPLIED)
    b.active(values)
    b.ask("Cancel", stored, RECORD, APPLIED)
    b.log(1, 1)


def cancel(b):
    values = recipe(100)
    i = b.prepare(values)
    b.ask("Cancel", i, RECORD, CANCELLED)  # before the submission
    b.submit(i, values, RECORD, CANCELLED)
    j = b.prepare(values)
    b.hold(True)
    b.submit(j, values, RECORD, PENDING)
    b.ask("Cancel", j, RECORD, PENDING, 0, 1)  # the task decides
    b.ask("Status", j, RECORD, PENDING, 0, 1)
    b.hold(False)
    b.settle(j, CANCELLED)
    b.submit(j, values, RECORD, CANCELLED)
    b.active(START)
    b.log(3, 0)


def online_change(b):
    values = recipe(100)
    i, j = b.prepare(values), b.prepare(values)
    b.hold(True)
    b.submit(j, values, RECORD, PENDING)
    b.command(ONLINE_CHANGE)
    b.submit(i, values, RECORD, REJECTED, REVISION)  # on receipt
    b.hold(False)
    b.settle(j, REJECTED, REVISION)  # when it was to be applied
    b.active(START)
    b.apply(101)  # with the revision of now


def restart_with_records(b):
    i, _ = b.apply(100)
    b.hold(True)
    values = recipe(200)
    j = b.prepare(values)
    b.submit(j, values, RECORD, PENDING)
    b.command(RESTART_WITH)
    b.hold(False)
    b.ask("Status", i, RECORD, APPLIED)
    b.ask("Status", j, RECORD, REJECTED, RESTART)
    b.submit(j, values, RECORD, REJECTED, RESTART)
    b.active(recipe(100))


def restart_without_records(b):
    """Applied before the restart, and nothing can tell that any more."""
    i, values = b.apply(100)
    b.command(RESTART_WITHOUT)
    for method, more in (("Status", {}), ("Cancel", {}), ("Submit", {"values": values})):
        b.ask(method, i, GENERATION, **more)
    b.log(2, 1)
    j, _ = b.apply(200)
    if j["generation"] == i["generation"]:
        raise Failed("the generation is that of before the restart")


def restart_without_generation(b):
    values = recipe(100)
    i = b.prepare(values)
    b.command(RESTART_NO_GENERATION)
    b.submit(i, values, NO_GENERATION)
    b.ask("Cancel", i, NO_GENERATION)
    b.ask("Status", i, NO_GENERATION)
    d = b.describe()
    if d["generation"] != ZERO or d["freeForSubmit"] or d["freeForCancel"]:
        raise Failed("the description is %s" % d)
    b.active(START)


def rollover(b):
    i, _ = b.apply(100)
    b.hold(True)
    values = recipe(200)
    j, k, m = b.prepare(values), b.prepare(values), b.prepare(values)
    b.submit(j, values, RECORD, PENDING)
    b.command(END_GENERATION)
    b.submit(k, values, CLOSING)
    b.ask("Cancel", m, RECORD, CANCELLED)
    if b.describe()["flags"] != 1 or b.describe()["generation"] != i["generation"]:
        raise Failed("the generation ended with a pending transaction")
    b.hold(False)
    b.settle(j, APPLIED)
    b.next_generation(i)
    b.ask("Status", i, RECORD, APPLIED)  # of the generation before, for Status only
    b.ask("Status", k, GENERATION)
    b.submit(i, recipe(100), GENERATION)
    b.ask("Cancel", i, GENERATION)
    b.active(values)
    b.apply(300)


def capacity(b):
    first, _ = b.apply(0)
    rest = [b.apply(n)[0] for n in range(1, 6)]
    values = recipe(100)
    i, j, k = b.prepare(values), b.prepare(values), b.prepare(values)
    b.submit(i, values, FULL)
    b.ask("Status", i, NO_RECORD)
    b.ask("Cancel", i, RECORD, CANCELLED)  # of the records that are for this only
    b.ask("Cancel", j, RECORD, CANCELLED)
    b.ask("Cancel", k, FULL)
    d = b.describe()
    if (d["freeForSubmit"], d["freeForCancel"]) != (0, 0):
        raise Failed("the description is %s" % d)
    b.submit(first, recipe(0), RECORD, APPLIED)  # none was dropped
    b.ask("Status", rest[-1], RECORD, APPLIED)
    b.active(recipe(5))


def contradictions(b):
    """Wrong answers on demand, and right ones afterwards. A client under test has to refuse them."""
    i, _ = b.apply(100)
    right = [b.call("Status", identity=i), b.describe()]
    for n in FAULTS:
        b.fault(n)
        wrong = [b.call("Status", identity=i), b.describe()]
        if wrong == right:
            raise Failed("the fault %d changes nothing" % n)
        b.fault(0)
        if [b.call("Status", identity=i), b.describe()] != right:
            raise Failed("the fault %d stays" % n)


SCENARIOS = [applied, digest_of_sent_bytes, rejected, duplicate, refused, answers_without_a_record, protected, lost_answer, cancel, online_change, restart_with_records,
             restart_without_records, restart_without_generation, rollover, capacity, contradictions]


def name(scenario):
    return "transaction." + scenario.__name__.replace("_", "-")
