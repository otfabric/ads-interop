#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests the adapter images against the container contract and each other.

    scripts/selftest.py smoke  <adapter>...   the contract, one adapter at a time
    scripts/selftest.py matrix <adapter>...   tests/cases.tsv: every client against
                                              every server among the adapters, and
                                              tests/method-cases.tsv and
                                              tests/type-cases.tsv and tests/file-cases.tsv
                                              with the fixtures "methods", "types"
                                              and "files", and the
                                              scenarios of docs/TRANSACTIONS.md
    scripts/selftest.py secure <adapter>...   tests/cases.tsv over Secure ADS, for the
                                              adapters that have it, and who is refused
    scripts/selftest.py mqtt   <adapter>...   the tables of tests/ over ADS over MQTT,
                                              for the adapters that have it, and what
                                              happens without the broker or a device.
                                              RECORD=1 takes over the outcomes

The images are ${REGISTRY}/ads-interop-<adapter>:${VERSION}, or what
ADAPTER_IMAGE_<adapter> says for one (a "-" of the name is a "_" there). The
outcome goes to reports/<mode>/results.json (interop-result-v1); every document
is checked against schemas/ when the jsonschema package is installed, and
REQUIRE_SCHEMA=1 makes the package mandatory.

GATE=<adapter> tests one adapter that is not among those of a release: matrix,
secure and mqtt run the pairs with it only, as the adapters declare them, and
compare nothing with the recorded outcomes. Its results say "gate", go to
reports/gate/<mode>, and are never evidence for the functionality matrix.
GATE_TABLES=<directory> adds the lines of its files to the tables of tests/
with the same names, so the known differences of such an adapter stay with it. ONLY=<regular expression> runs the
cases of the matrix whose IDs start like it, prints them, and writes them to
reports/part, which counts as no evidence.

Every pair of client and server has a server of its own, so writes do not
collide, and every container an address of its own (REQUIREMENTS.md R7).
"""

import calendar
import concurrent.futures
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import certificates
import fixture
import functionality
import interop_result
import transactions

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = os.environ.get("REGISTRY", "ghcr.io/otfabric")
VERSION = os.environ.get("VERSION", "dev")
RUN = "%s-%d" % (os.environ.get("RUN_PREFIX", "ads-interop"), os.getpid())  # of the names of its containers and its network
GATE = os.environ.get("GATE")
REPORTS = ROOT / "reports" / "gate" if GATE else ROOT / "reports"


class Fixture:
    """A fixture, and the cases that run against a server with it."""

    def __init__(self, name):
        self.name = name
        self.doc, self.types = fixture.load(ROOT / "fixtures" / name / "fixture.json")
        self.symbols = {s["name"]: s for s in fixture.symbols(self.doc, self.types)}
        self.declared = {s["name"]: s for s in self.doc["symbols"]}


BASELINE = Fixture("baseline")
DOC = BASELINE.doc
# The tables of tests/ and their fixtures, in the order in which they run.
SUITES = [("cases.tsv", BASELINE), ("method-cases.tsv", Fixture("methods")), ("type-cases.tsv", Fixture("types")),
          ("file-cases.tsv", Fixture("files"))]
EXIT = {"ads-error": 1, "unsupported": 3, "timeout": 4, "protocol-error": 5, "connect-failed": 6}
SERVER_IP, CLIENT_IP = 10, 110  # of the first pair; the next ones count up


def image(adapter):
    return os.environ.get("ADAPTER_IMAGE_" + adapter.replace("-", "_")) or "%s/ads-interop-%s:%s" % (REGISTRY, adapter, VERSION)


def docker(*args, timeout=60, check=True):
    p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError("docker %s: %s" % (args[0], p.stderr.strip()))
    return p


class Network:
    """A Docker network with a subnet of its own; the first free one of 10.213.N.0/24."""

    def __init__(self, name):
        self.name = name

    def __enter__(self):
        first = os.getpid()
        for n in range(first, first + 256):
            self.prefix = "10.213.%d." % (n % 256)
            p = docker("network", "create", "--subnet", self.prefix + "0/24", "--label", "ads-interop=1", self.name, check=False)
            if p.returncode == 0:
                return self
            if "overlap" not in p.stderr:
                raise RuntimeError(p.stderr.strip())
        raise RuntimeError("no free subnet")

    def __exit__(self, *_):
        ids = docker("ps", "-aq", "--filter", "network=" + self.name).stdout.split()
        if ids:
            docker("rm", "-f", *ids, check=False)
        docker("network", "rm", self.name, check=False)


# ---- documents ---------------------------------------------------------------

def schema_error(name, doc):
    try:
        import jsonschema
    except ImportError:
        return None
    try:
        jsonschema.validate(doc, json.loads((ROOT / "schemas" / name).read_text()))
    except jsonschema.ValidationError as e:
        return "not as schemas/%s: %s" % (name, e.message)
    return None


def capabilities(adapter):
    out = docker("run", "--rm", image(adapter), "print-capabilities").stdout
    try:
        return json.loads(out)
    except ValueError:
        raise SystemExit("%s: print-capabilities prints no JSON: %r" % (adapter, out[:200])) from None


# ---- cases -------------------------------------------------------------------

def table(name, columns):
    """The lines of a table of tests/, and behind them those of the file with its name in GATE_TABLES."""
    rows, more = [], os.environ.get("GATE_TABLES")
    for path in [ROOT / "tests" / name, *([Path(more) / name] if more else [])]:
        for line in path.read_text().splitlines() if path.exists() or path.parent == ROOT / "tests" else ():
            if line and not line.startswith("#"):
                row = line.split("\t")
                if len(row) != columns:
                    raise SystemExit("%s: %r has %d columns, not %d" % (path, row[0], len(row), columns))
                rows.append(row)
    return rows


def extra(name, columns):
    """The lines of a table that tests/ does not have: of the file with that name in GATE_TABLES, if there is one."""
    path = Path(os.environ.get("GATE_TABLES") or ROOT / "tests") / name
    rows = [line.split("\t") for line in path.read_text().splitlines() if line and not line.startswith("#")] if path.exists() else []
    for row in rows:
        if len(row) != columns:
            raise SystemExit("%s: %r has %d columns, not %d" % (path, row[0], len(row), columns))
    return rows


def gated(pairs):
    """The pairs that a run tests: with GATE, those with that adapter."""
    return [p for p in pairs if not GATE or GATE in p]


def promised(suite, pairs, adapters):
    """With GATE, stops when the pairs are not those of pairs.tsv in GATE_TABLES (suite, client, server), as far as their
    adapters are in this run: an image that no longer declares something has to fail here and not to shrink the test."""
    if not GATE:
        return
    wanted = {(c, s) for name, c, s in extra("pairs.tsv", 3) if name == suite and {c, s} <= set(adapters)}
    if not wanted:
        raise SystemExit("%s: pairs.tsv has no pair for %s" % (suite, ", ".join(adapters)))
    wrong = ["%s > %s: %s" % (*p, "no longer declared" if p in wanted else "declared, and not in pairs.tsv") for p in sorted(wanted ^ set(pairs))]
    if wrong:
        raise SystemExit("%s: %s" % (suite, "; ".join(wrong)))


def value_of(word, fx):
    """<keyword>:<symbol>[=<JSON>] -> (type, value)"""
    name, _, value = word.partition(":")[2].partition("=")
    symbol = fx.declared[name]
    return symbol["type"], json.loads(value) if value else symbol["value"]


def data(word, fx=BASELINE):
    """data:<symbol>[=<JSON>] -> hex"""
    return fixture.encode(fx.types, *value_of(word, fx)).hex()


def canonical(types, name, value):
    """A decoded value with one form for each number that means the same: a REAL
    may have any digits that round to it. Anything unexpected stays as it is."""
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if name in ("REAL", "LREAL"):
        try:
            return struct.unpack("<f", struct.pack("<f", value))[0] if name == "REAL" and number else float(value) if number else value
        except OverflowError:
            return value
    if (found := fixture.array(name)) and isinstance(value, list):
        return [canonical(types, fixture.element(*found), v) for v in value]
    t = types.get(name, {})
    if t.get("kind") in fixture.STRUCTURES and isinstance(value, dict):
        members = {m["name"]: m["type"] for m in t["members"]}
        return {k: canonical(types, members.get(k, ""), v) for k, v in value.items()}
    return canonical(types, t["base"], value) if "base" in t else value


def without(document, path):
    """A copy with null at a path like symbols.type, in every element of a list."""
    if isinstance(document, list):
        return [without(d, path) for d in document]
    key, _, rest = path.partition(".")
    if not isinstance(document, dict) or key not in document:
        return document
    return {**document, key: without(document[key], rest) if rest else None}


def sum_item(word, fx=BASELINE):
    """An item of a sum command: at:<symbol> reads it, to:<symbol>=<hex> writes it."""
    kind, _, rest = word.partition(":")
    name, _, value = rest.partition("=")
    if kind == "at":
        return "%(indexGroup)d:%(indexOffset)d:%(size)d" % fx.symbols[name]
    if kind == "to":
        return "%d:%d:%s" % (fx.symbols[name]["indexGroup"], fx.symbols[name]["indexOffset"], value)
    return word


def arguments(text, fx=BASELINE):
    out = []
    for word in [] if text == "-" else text.split(" "):
        if word.startswith("size:"):
            out.append(str(fx.symbols[word[5:]]["size"]))
        elif word.startswith("data:"):
            out.append(data(word, fx))
        elif out and out[-1] == "--items":
            out.append(",".join(sum_item(w, fx) for w in word.split(",")))
        elif word.startswith("at:"):
            s = fx.symbols[word[3:]]
            out += ["--index-group", str(s["indexGroup"]), "--index-offset", str(s["indexOffset"])]
        else:
            out.append(word)
    return out


def expected(text, fx=BASELINE):
    """(exit status, result or None, ADS error or None). A result ... is any."""
    code, _, number = text.partition(" ")
    if code in EXIT:
        return EXIT[code], None, int(number) if number else None
    if text == "symbols":
        return 0, {"symbols": list(fx.symbols.values())}, None
    if text == "types":
        return 0, {"types": fixture.declared(fx.doc, fx.types)}, None
    if text == "any":
        return 0, ..., None
    if text.startswith("symbol:"):
        return 0, fx.symbols[text[7:]], None
    if text.startswith("data:"):
        return 0, {"data": data(text, fx)}, None
    if text.startswith("zeros:"):
        return 0, {"data": "00" * int(text[6:])}, None
    if text.startswith("files:"):
        return 0, {"files": [{"name": n, "size": int(size)} for n, size in (w.split("=") for w in text[6:].split(","))]}, None
    if text.startswith("samples:"):
        return 0, {"samples": [{"data": d, "timestamp": "now"} for d in text[8:].split(",")]}, None
    if text.startswith("value:"):
        return 0, {"value": canonical(fx.types, *value_of(text, fx))}, None
    return 0, json.loads(text), None


def timed(samples):
    """The samples with "now" for each time stamp of today that is not before the last one."""
    last, out = "", []
    for s in samples:
        stamp = s["timestamp"]
        try:
            age = abs(time.time() - calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))) if stamp else None
        except ValueError:
            age = None
        key = (stamp or "").rstrip("Z").ljust(27, "0") if "." in (stamp or "") else (stamp or "").rstrip("Z") + ".0000000"
        good = age is not None and age < 86400 and key >= last
        last = key
        out.append({**s, "timestamp": "now" if good else stamp})
    return out


def mismatch(want, operation, adapter, status, stdout, fx=BASELINE, typ=None):
    """Why an answer is not the expected one, or None. typ is the type of a decoded value."""
    try:
        doc = json.loads(stdout)
    except ValueError:
        return "exit %d and no JSON on stdout: %r" % (status, stdout[:200])
    bad = schema_error("ads-result.schema.json", doc)
    if bad:
        return bad
    if (doc["adapter"], doc["operation"], doc["ok"]) != (adapter, operation, status == 0):
        return "exit %d with a document of another outcome: %s" % (status, stdout.strip()[:300])
    if not doc["ok"] and EXIT[doc["error"]["code"]] != status:
        return "exit %d with error code %s" % (status, doc["error"]["code"])
    got = (status, doc["result"], doc["error"]["adsError"] if doc["error"] else None)
    if want[1] is ... and got[0] == 0:
        return None
    # A field that the library does not give has to be null, and no other one.
    for name, op, path in table("not-given.tsv", 3) if want[1] else ():
        if (name, op) == (adapter, operation):
            want = (want[0], without(want[1], path), want[2])
    if got[1] and operation == "symbols":  # the order is not part of the contract
        got[1]["symbols"].sort(key=lambda s: (s["indexGroup"] or 0, s["indexOffset"] or 0))
    if got[1] and want[1] and operation == "types":  # a server has other types too
        names = [t["name"] for t in want[1]["types"]]
        got[1]["types"] = sorted((t for t in got[1]["types"] if t["name"] in names), key=lambda t: names.index(t["name"]))
    if got[1] and operation == "file-list":
        got[1]["files"].sort(key=lambda f: f["name"])
    if got[1] and operation == "subscribe":
        got[1]["samples"] = timed(got[1]["samples"])
    if got[1] and typ:
        got[1]["value"] = canonical(fx.types, typ, got[1]["value"])
    # JSON has one kind of number; a boolean is not one.
    if json.dumps(got, sort_keys=True) != json.dumps(want, sort_keys=True):
        return "want %s, got %s" % (json.dumps(want)[:300], stdout.strip()[:300])
    return None


class Results:
    def __init__(self, suite):
        self.suite, self.rows, self.started = suite, [], interop_result.now()
        self.waivers = {}

    def add(self, rid, roles, outcome, start, reason=None, waiver=None):
        row = {"id": "%s.%s" % (self.suite, rid), "suite": self.suite, "feature": rid.split(".")[0], "roles": roles,
               "outcome": outcome, "durationMs": int((time.monotonic() - start) * 1000)}
        if reason:
            row["reason"] = reason
        if waiver:
            row["waiver"] = waiver
        self.rows.append(row)

    def finish(self, adapters, floor):
        implementations = []
        for adapter, caps in adapters.items():
            up = caps["upstream"]
            entry = {"name": adapter, "upstream": up["name"], "version": up["version"], "license": up["license"], "independent": up["independentEngine"]}
            if "revision" in up:
                entry["revision"] = up["revision"]
            digest = interop_result.repo_digest(image(adapter))
            if digest:
                entry["image"] = digest
            implementations.append(entry)
        doc = {"schemaVersion": "1.0", "repository": interop_result.REPOSITORY,
               "interopVersion": interop_result.version_field(ROOT, "interop_version"),
               "contractVersion": interop_result.version_field(ROOT, "contract_version"),
               "gitSha": interop_result.git_sha(str(ROOT)), "startedAt": self.started, "finishedAt": interop_result.now(),
               "host": interop_result.host(), "implementations": implementations, "waivers": list(self.waivers.values()),
               "reproduce": "%sVERSION=%s scripts/selftest.py %s %s" % ("GATE=%s " % GATE if GATE else "", VERSION, self.suite, " ".join(adapters)),
               "results": sorted(self.rows, key=lambda r: (sorted(r["roles"].items()), r["id"]))}
        if GATE:
            doc["gate"] = GATE
        # Per pair, by the engines that versions.yaml declares: our own stack with another engine is independent
        # verification of it, and with its own engine on every side it is not.
        interop_result.classify(doc["results"], functionality.engines(ROOT))
        out = REPORTS / self.suite
        out.mkdir(parents=True, exist_ok=True)
        interop_result.write(out / "results.json", doc)
        bad = interop_result.schema_errors(doc) + interop_result.problems(doc, floor)
        print("%s: %s" % (self.suite, ", ".join("%d %s" % (n, o) for o, n in doc["summary"].items() if n)))
        for kind, summary in interop_result.by_class(doc["results"]).items():
            print("  %s: %s" % (interop_result.CLASSES[kind], ", ".join("%d %s" % (n, o) for o, n in summary.items() if n)))
        for line in bad:
            print("FAIL " + line)
        return 1 if bad else 0


# ---- matrix ------------------------------------------------------------------

class Client:
    """A client at an address of its own. Every operation is a process of its own, in one container:
    to start a container takes many times as long as an operation. Nothing is left in it, as its file
    system is read-only."""

    def __init__(self, net, name, adapter, ip, tls=None, mqtt=None):
        self.net, self.name, self.adapter, self.ip, self.tls, self.mqtt = net, name, adapter, ip, tls, mqtt
        self.entrypoint = json.loads(docker("inspect", "-f", "{{json .Config.Entrypoint}}", image(adapter)).stdout)
        self.start()

    def start(self):
        docker("run", "-d", "--init", "--name", self.name, "--read-only", "--network", self.net.name, "--ip", self.net.prefix + str(self.ip), *mounted(self.tls),
               "--entrypoint", "sleep", image(self.adapter), "infinity")

    def run(self, server_ip, operation, args, local=None, timeout=60):
        base = {"--host": self.net.prefix + str(server_ip), "--target-netid": DOC["netId"], "--target-port": str(DOC["adsPort"]),
                "--local-netid": net_id(local or self.ip)}
        if self.mqtt:
            del base["--host"]
            base |= {"--mqtt": self.mqtt[0], "--mqtt-network": self.mqtt[1]}
        if self.tls:
            base |= {"--tls-cert": "/tls/client.pem", "--tls-ca": "/tls/ca.pem"}
        args = list(args)
        for flag in ("--port", "--target-netid", "--target-port", "--tls-cert", "--tls-ca", "--mqtt", "--mqtt-network"):  # a case may have its own
            if flag in args:
                at = args.index(flag)
                base[flag] = args[at + 1]
                del args[at:at + 2]
        base = {flag: value for flag, value in base.items() if value is not None}
        try:
            return docker("exec", self.name, *self.entrypoint, "client", operation, *(w for pair in base.items() for w in pair), *args, check=False, timeout=timeout)
        except subprocess.TimeoutExpired:  # the process goes on without the command: end it with its container
            self.stop()
            self.start()
            raise

    def stop(self):
        docker("rm", "-f", self.name, check=False)


def mounted(tls):
    return ["--volume", "%s:/tls:ro" % tls] if tls else []


def net_id(ip):
    return "192.0.2.%d.1.1" % ip


def start_server(net, adapter, ip, client_ips, *args, tls=None, mqtt=None, command="server"):
    name = "%s-server-%d" % (RUN, ip)
    routes = [w for c in client_ips for w in ("--route", "%s=%s%d" % (net_id(c), net.prefix, c))]
    if mqtt:
        routes = ["--mqtt", mqtt[0], "--mqtt-network", mqtt[1]]
    if tls and "--tls-cert" not in args:
        args += ("--tls-cert", "/tls/server.pem", "--tls-ca", "/tls/ca.pem")
    docker("run", "-d", "--name", name, "--read-only", "--tmpfs", "/run/ads-interop:uid=10001", "--network", net.name,
           "--ip", net.prefix + str(ip), *mounted(tls), image(adapter), command, *routes, *args)
    deadline = time.monotonic() + 60
    while docker("exec", name, "test", "-f", "/run/ads-interop/ready", check=False).returncode:
        running = docker("inspect", "-f", "{{.State.Running}}", name).stdout.strip()
        if running != "true" or time.monotonic() > deadline:
            raise RuntimeError("%s does not get ready: %s" % (adapter, docker("logs", name).stderr[-500:]))
        time.sleep(0.1)
    return name


ON_UDP = ("identify", "add-route")  # no connection: neither TLS nor a broker carries them


def why_not(rid, operation, client, server, caps, fx, not_done, connection=None):
    """(outcome, reason) of a case that cannot run; None when it can. Unsupported is what a side does not declare. Not
    tested is what this run cannot tell: a case before it did not do its part, the server has no such fixture, or the
    run is about a connection (Secure ADS, a broker) and the operation is one on UDP."""
    first = rid.partition("-readback")[0]  # <case>-readback checks what <case> wrote
    if first in not_done:
        return "not-tested", "dependency: %s wrote nothing" % first
    if operation not in caps[client]["clientOperations"]:
        return "unsupported", "%s does not declare %s" % (client, operation)
    if fx.name not in caps[server].get("fixtures", ["baseline"]):
        return "not-tested", "fixture: the server of %s has no %s" % (server, fx.name)
    if operation not in caps[server]["serverOperations"]:
        return "unsupported", "the server of %s does not declare %s" % (server, operation)
    if connection and operation in ON_UDP:
        return "not-tested", "transport: %s is on UDP, and this run is about %s" % (operation, connection)
    return None


def waive(results, client, difference, reproduced):
    name = "%s.%s" % (difference[4], client)
    results.waivers[name] = {"id": name, "scope": "client@" + client, "evidence": interop_result.evidence(str(ROOT), difference[5]), "reproduced": reproduced}
    return name


def judge(results, rid, roles, start, want, difference, operation, status, stdout, fx=BASELINE, typ=None):
    """Adds the outcome of one answer, and returns whether it is the known difference, a row of tests/known-differences.tsv."""
    client = roles["client"]
    bad = mismatch(want, operation, client, status, stdout, fx, typ)
    if not difference:
        results.add(rid, roles, "fail" if bad else "pass", start, bad)
        return False
    other = mismatch(expected(difference[3], fx), operation, client, status, stdout, fx, typ)
    waiver = waive(results, client, difference, other is None)
    if other is None:
        results.add(rid, roles, "known-difference", start, difference[3], waiver)
        return True
    # Listed for this very case, so a pass is a change that somebody has to look at.
    results.add(rid, roles, "fail", start, bad or "passes, and tests/known-differences.tsv lists it")
    return False


# Differences that depend on which of two messages is faster, with what puts the value back. Their cases
# run ATTEMPTS times. Each answer is the expected one or exactly the difference, and how often is recorded.
RACES = {name: ("write", ["--symbol", "Main.watched", "--data", "0a00"]) for name in ("first-sample-before-the-handle", "first-sample-twice", "first-sample-twice-inferred")}
ATTEMPTS = 5


def race(results, rid, roles, start, run, operation, args, want, differences, fx=BASELINE):
    """Adds the outcome of a case whose differences are a race, and returns whether one was seen."""
    client, seen = roles["client"], dict.fromkeys((d[4] for d in differences), 0)
    back_operation, back_args = RACES[differences[0][4]]
    for n in range(ATTEMPTS):
        if n:  # else the case would wait for a change that is none
            back = run(back_operation, back_args)
            bad = mismatch((0, {}, None), back_operation, client, back.returncode, back.stdout, fx)
            if bad:
                results.add(rid, roles, "fail", start, "attempt %d, the value before it: %s" % (n + 1, bad))
                return False
        p = run(operation, args)
        bad = mismatch(want, operation, client, p.returncode, p.stdout, fx)
        if not bad:
            continue
        name = next((d[4] for d in differences if not mismatch(expected(d[3], fx), operation, client, p.returncode, p.stdout, fx)), None)
        if name is None:
            results.add(rid, roles, "fail", start, "attempt %d: %s" % (n + 1, bad))
            return False
        seen[name] += 1
    counts = "the expected answer in %d of %d attempts, %s" % (ATTEMPTS - sum(seen.values()), ATTEMPTS, ", ".join("%s in %d" % s for s in seen.items()))
    if not any(seen.values()):
        results.add(rid, roles, "pass", start, counts)
        return False
    waivers = [waive(results, client, d, True) for d in differences if seen[d[4]]]
    results.add(rid, roles, "known-difference", start, counts, waivers[0])  # a row has one: the counts name each
    return True


def is_race(known, client, server, rid):
    return any(k[0] == client and k[1] == server and k[4] in RACES and re.fullmatch(k[2], rid) for k in known)


def pair(net, results, caps, client, server, n, cases, known, fx, tls=None, mqtt=None, network=None):
    """Runs the cases of a table. With mqtt, the client is in the network that network says, or in that of the server."""
    ip, server_ip = CLIENT_IP + n, SERVER_IP + n
    roles = {"client": client, "server": server, **({"through": RELAY} if network else {})}
    name = start_server(net, server, server_ip, [ip], *(["--fixture", fx.name] if fx is not BASELINE else []), tls=tls, mqtt=mqtt)
    peer = Client(net, "%s-client-%d" % (RUN, ip), client, ip, tls, mqtt and (mqtt[0], network or mqtt[1]))
    not_done = set()
    for rid, operation, args, expectation in cases:
        start = time.monotonic()
        cannot = why_not(rid, operation, client, server, caps, fx, not_done, "Secure ADS" if tls else "ADS over MQTT" if mqtt else None)
        if cannot:
            not_done.add(rid)
            results.add(rid, roles, cannot[0], start, cannot[1])
            continue
        difference = next((k for k in known if k[0] == client and k[1] == server and re.fullmatch(k[2], rid)), None)
        if rid == "error.timeout":
            docker("pause", name)
        try:
            if difference and difference[4] in RACES:
                race(results, rid, roles, start, lambda *a: peer.run(server_ip, *a), operation, arguments(args, fx), expected(expectation, fx),
                     [k for k in known if k[0] == client and k[1] == server and k[4] in RACES and re.fullmatch(k[2], rid)], fx)
                continue
            p = peer.run(server_ip, operation, arguments(args, fx))
        except subprocess.TimeoutExpired:
            results.add(rid, roles, "fail", start, "still running after 60 s")
            continue
        if p.returncode >= 125:
            results.add(rid, roles, "infra-error", start, p.stderr.strip()[-300:] or "docker exit %d" % p.returncode)
            continue
        typ = value_of(expectation, fx)[0] if expectation.startswith("value:") else None
        reproduced = judge(results, rid, roles, start, expected(expectation, fx), difference, operation, p.returncode, p.stdout, fx, typ)
        if reproduced and expected(difference[3], fx)[0]:
            not_done.add(rid)  # so <case>-readback has nothing to read
    peer.stop()
    docker("rm", "-f", name, check=False)


def scenario(net, results, client, server, n, test, known=()):
    """One scenario of transactions.py, with a server of its own. A known difference of one is another ADS error for a
    write that the program refuses, "ads-error N": the scenario then runs with that number, and checks all the rest."""
    ip, server_ip, start = CLIENT_IP + n, SERVER_IP + n, time.monotonic()
    roles, rid = {"client": client, "server": server}, transactions.name(test)
    difference = next((k for k in known if k[0] == client and k[1] == server and re.fullmatch(k[2], rid)), None)
    if difference and not re.fullmatch(r"ads-error \d+", difference[3]):
        raise SystemExit("%s, %s > %s: a known difference of a scenario is \"ads-error N\", not %r" % (rid, client, server, difference[3]))
    name = start_server(net, server, server_ip, [ip], "--fixture", "transactions")
    peer = Client(net, "%s-client-%d" % (RUN, ip), client, ip)

    def run(operation, *flags):
        p = peer.run(server_ip, operation, flags)
        if p.returncode >= 125:
            raise RuntimeError(p.stderr.strip()[-300:])
        doc = json.loads(p.stdout)
        bad = schema_error("ads-result.schema.json", doc)
        if bad:
            raise transactions.Failed(bad)
        return p.returncode, doc
    try:
        if difference:
            test(transactions.Bench(run, int(difference[3].split()[1])))
            results.add(rid, roles, "known-difference", start, difference[3], waive(results, client, difference, True))
        else:
            test(transactions.Bench(run))
            results.add(rid, roles, "pass", start)
    except (transactions.Failed, ValueError, KeyError) as e:
        if difference:  # as it is listed, and with the error of the contract too: somebody has to look
            waive(results, client, difference, False)
        results.add(rid, roles, "fail", start, "%s: %s" % (type(e).__name__, e))
    peer.stop()
    docker("rm", "-f", name, check=False)


def matrix(adapters):
    caps = {a: capabilities(a) for a in adapters}
    known = table("known-differences.tsv", 6)
    only = os.environ.get("ONLY")
    suites = [([c for c in table(name, 4) if not only or re.match(only, c[0])], fx) for name, fx in SUITES]
    results = Results("part" if only else "matrix")
    for a in adapters:
        if caps[a]["roles"]["server"] and "serverOperations" not in caps[a]:
            raise SystemExit("%s: a server without serverOperations" % a)
    pairs = gated([(c, s) for s in adapters if caps[s]["roles"]["server"] for c in adapters if caps[c]["roles"]["client"]])
    promised("matrix", pairs, adapters)
    scenarios = [t for t in transactions.SCENARIOS if not only or re.match(only, transactions.name(t))]
    with Network(RUN) as net, concurrent.futures.ThreadPoolExecutor(min(10, os.cpu_count() or 4)) as pool:
        jobs, n = {}, 0
        for cases, fx in suites:
            for c, s in pairs:
                # The commands each side needs for any of the cases at all.
                both = set(caps[c]["clientOperations"]) & set(caps[s]["serverOperations"]) & {case[1] for case in cases}
                if fx.name in caps[s].get("fixtures", ["baseline"]) and both - ({"read"} if fx.name == "methods" else set()):
                    jobs[pool.submit(pair, net, results, caps, c, s, n, cases, known, fx)] = (c, s)
                    n += 1
                    continue
                not_done = set()
                for rid, operation, *_ in cases:
                    outcome, reason = why_not(rid, operation, c, s, caps, fx, not_done) or ("not-tested", "dependency: nothing else of this fixture can run")
                    not_done.add(rid)
                    results.add(rid, {"client": c, "server": s}, outcome, time.monotonic(), reason)
        for c, s in pairs:
            missing = [a for a, key in ((c, "clientOperations"), (s, "serverOperations")) if "call" not in caps[a][key]]
            if not missing:
                for test in scenarios:
                    jobs[pool.submit(scenario, net, results, c, s, n, test, known)] = (c, s)
                    n += 1
            for test in scenarios if missing else ():
                results.add(transactions.name(test), {"client": c, "server": s}, "unsupported", time.monotonic(), "%s does not declare call" % missing[0])
        for job in concurrent.futures.as_completed(jobs):
            if job.exception():
                c, s = jobs[job]
                results.add("harness", {"client": c, "server": s}, "infra-error", time.monotonic(), str(job.exception()))
    for bad in () if only else functionality.incomplete(results.rows, functionality.every_case(ROOT), pairs):
        results.add("harness", {"client": "all", "server": "all"}, "infra-error", time.monotonic(), bad)
    for row in results.rows if only else ():
        print("%-20s %-16s %-16s %-30s %s" % (row["outcome"], row["roles"]["client"], row["roles"]["server"], row["id"].partition(".")[2], row.get("reason", "")))
    out = REPORTS / results.suite
    out.mkdir(parents=True, exist_ok=True)
    (out / "capabilities.json").write_text(json.dumps(caps, indent=1) + "\n")
    return results.finish(caps, floor=1 if only else 20 * len(pairs))


# ---- secure ------------------------------------------------------------------

# Who is tested with whom, whatever the adapters say they can: one that no longer
# says so has to fail here and not to shrink the test.
SECURE_PAIRS = {
    "shared-ca": [("beckhoff-dotnet", "beckhoff-dotnet"), ("adslib", "beckhoff-dotnet")],
    "fingerprint": [("beckhoff-dotnet", "adslib"), ("adslib", "adslib")],  # with the test target
}
# Case: (certificate of the server, flags of the client).
SHARED_CA = {
    "secure.trusted": ("server", []),
    "secure.client-of-another-ca": ("server", ["--tls-cert", "/tls/other-client.pem"]),
    "secure.server-of-another-ca": ("other-server", []),
    "secure.name-of-the-server": ("client", []),
    "secure.without-tls": ("server", ["--tls-cert", None, "--tls-ca", None, "--port", "8016"]),
}
# Case: (flags of the target, whether the client expects another fingerprint).
FINGERPRINT = {
    "fingerprint.tls-1.2": ([], False),
    "fingerprint.tls-1.3": (["--tls-version", "1.3"], False),
    "fingerprint.another": ([], True),
    "fingerprint.unknown-certificate": (["--error", "3"], False),
    "fingerprint.not-allowed": (["--ams-allowed", "0"], False),
}
# What the server has to say about a refused connection, for "*" or one client.
ROUTER_SAYS = {
    ("secure.client-of-another-ca", "*"): r"Secure ADS connection of '%(netid)s' .* refused with 'UnknownCert': certificate 'CN=client' not trusted",
    ("secure.server-of-another-ca", "adslib"): r"TLS handshake failed .*alert unknown ca",
    ("secure.without-tls", "*"): r"TLS handshake failed \(Cannot determine the frame size",
}
# What the client says when it is the one that refuses, or is told a reason. AdsLib
# gives an error code only: what it does is seen at the other side.
CLIENT_SAYS = {
    ("secure.server-of-another-ca", "beckhoff-dotnet"): r"TLS handshake with .* failed \(the target certificate 'CN=server' is not trusted",
    ("secure.name-of-the-server", "beckhoff-dotnet"): r"TLS handshake with .* failed \(the target certificate 'CN=client' doesn't match the host name",
    ("fingerprint.another", "beckhoff-dotnet"): r"TLS handshake with .* failed \(fingerprint mismatch",
    ("fingerprint.unknown-certificate", "beckhoff-dotnet"): r"refused the connection: unknown certificate",
    ("fingerprint.not-allowed", "beckhoff-dotnet"): r"doesn't allow AMS communication",
}
REFUSED = (1, 4, 5)  # not 6: with that, there was no connection to refuse
SAYS_SERVER = "beckhoff-dotnet"  # whose words ROUTER_SAYS has, and whom the clients of CLIENT_SAYS talk about


def says(side, rid, client, server):
    """The regular expression for what the "router" or the "client" has to say about a refusal, or None. A client says
    the same to every server. An adapter of GATE_TABLES has its words in secure-says.tsv: side, client, server, case,
    regular expression, with "*" for every client or server. The side "client-early" is a client that refuses a
    server before it sends its own certificate: see refuses_early."""
    for row in extra("secure-says.tsv", 5):
        if row[0] in (side, side + "-early") and row[1] in ("*", client) and row[2] in ("*", server) and row[3] == rid:
            return row[4]
    if side == "router":
        return (ROUTER_SAYS.get((rid, client)) or ROUTER_SAYS.get((rid, "*"))) if server == SAYS_SERVER else None
    return CLIENT_SAYS.get((rid, client))


def refuses_early(rid, client, server):
    """Whether a client is known to end the handshake as soon as it has seen the certificate of the server, so that a
    test target never sees a certificate of the client. Then its own words are what shows why: secure-says.tsv."""
    return any(row[0] == "client-early" and row[1] == client and row[2] in ("*", server) and row[3] == rid for row in extra("secure-says.tsv", 5))


def judge_client(rid, client, status, doc, answered, server=SAYS_SERVER):
    """Why what a client says is not what it has to be, or None."""
    if answered:
        if status or doc["result"] != {"adsState": DOC["adsState"], "deviceState": DOC["deviceState"]}:
            return "it has no answer"
        return None
    if status not in REFUSED or doc["ok"] is not False:
        return "it is not refused"
    said = says("client", rid, client, server)
    if said and not re.search(said, doc["error"]["message"]):
        return "it does not say %r" % said
    return None


def judge_router(rid, client, netid, events, answered, server=SAYS_SERVER):
    """What is missing or wrong in the events of a server of the shared CA, or None."""
    accepted = [e for e in events if e["accepted"]]
    if answered:
        # A library that does not tell whose certificate it accepted has null there: tests/not-given.tsv.
        certificate = None if [server, "connection", "certificate"] in table("not-given.tsv", 3) else "CN=client"
        good = [e for e in accepted if (e["netId"], e["certificate"]) == (netid, certificate)]
        return None if len(good) == len(accepted) == 1 else "no connection, or another one, was accepted"
    if accepted:
        return "a connection was accepted"
    if not events:
        return "no connection was seen"
    said = says("router", rid, client, server)
    if said:
        said %= {"netid": re.escape(netid)} if "%(" in said else {}
        if not any(re.search(said, e["reason"] or "") for e in events):
            return "no connection was rejected with %r" % said
    elif not says("client", rid, client, server):
        return "nothing shows why this client is refused"
    return None


def judge_target(rid, netid, events, early=False):
    """What is missing or wrong in the events of a test target, or None. A client that failed looks whether the port
    is open: that is a connection without TLS, and shows nothing. early is a client that refuses before it sends its
    certificate (refuses_early): the target then has to have seen a connection, and nobody who told who it is."""
    tries = [e for e in events if e["clientCertificate"] and e["tlsVersion"]]
    known = [e for e in events if e["identified"]]
    requests = sum(e["requests"] for e in events)
    if early and rid == "fingerprint.another" and not tries:
        return None if events and not known and not requests else "no connection was seen, or the client told who it is"
    if not tries:
        return "no TLS connection with a certificate was seen"
    version = "1.3" if rid == "fingerprint.tls-1.3" else "1.2"
    if any(e["tlsVersion"] != version for e in tries):
        return "a connection has another version than TLS %s" % version
    if rid == "fingerprint.another":
        return "the client told who it is, or sent a request" if known or requests else None
    if not known:
        return "the client did not tell who it is"
    if any((e["netId"], e["flags"]) != (netid, 0x10) for e in known):  # 0x10: its certificate is self-signed
        return "the client told that it is another one"
    if rid.startswith("fingerprint.tls-"):
        return None if requests == 1 and [e["source"] for e in known] == [netid] else "not one request from the client"
    return "a refused client sent a request" if requests else None


def observed(name, judge, limit=15):
    """(events, what is wrong) of a server: waits until nothing is missing in what it says about its connections."""
    deadline = time.monotonic() + limit
    while True:
        events = [e for e in map(json.loads, docker("logs", name).stdout.splitlines()) if e["event"] == "connection"]
        bad = judge(events)
        if not bad or time.monotonic() > deadline:
            return events, bad
        time.sleep(0.1)


def shared_ca(net, results, client, server, n, tls):
    """Who is trusted has an answer, and who is not has none, for the reason that the case is about."""
    ip, server_ip = CLIENT_IP + n, SERVER_IP + n
    roles = {"client": client, "server": server}
    for rid, (own, args) in SHARED_CA.items():
        start = time.monotonic()
        name = start_server(net, server, server_ip, [ip], "--tls-cert", "/tls/%s.pem" % own, "--tls-ca", "/tls/ca.pem", tls=tls)
        peer = Client(net, "%s-client-%d" % (RUN, ip), client, ip, tls)
        p = peer.run(server_ip, "state", args)
        difference = next((k for k in table("secure-differences.tsv", 5) if k[:3] == [client, server, rid]), None)
        answered = rid == "secure.trusted" or difference is not None  # the difference is always that the client has its answer
        events, bad = observed(name, lambda e: judge_router(rid, client, net_id(ip), e, answered, server))
        bad = judge_client(rid, client, p.returncode, json.loads(p.stdout), answered, server) or bad
        if bad:
            bad = "%s%s; exit %d: %s; server: %s" % ("tests/secure-differences.tsv says it is answered: " if difference else "", bad, p.returncode, p.stdout.strip()[:400], events)
        if difference:
            waiver = "%s.%s" % (difference[3], client)
            results.waivers[waiver] = {"id": waiver, "scope": "client@" + client, "evidence": interop_result.evidence(str(ROOT), difference[4]), "reproduced": not bad}
            results.add(rid, roles, "fail" if bad else "known-difference", start, bad or "answered", None if bad else waiver)
        else:
            results.add(rid, roles, "fail" if bad else "pass", start, bad)
        peer.stop()
        docker("rm", "-f", name, check=False)


def fingerprints(net, results, client, target, n, tls):
    """A client against the test target of a library, which has only the state."""
    ip, server_ip = CLIENT_IP + n, SERVER_IP + n
    roles = {"client": client, "server": target}
    for rid, (args, change) in FINGERPRINT.items():
        start = time.monotonic()
        name = start_server(net, target, server_ip, [], *args, command="tls-target")
        ready = json.loads(docker("logs", name).stdout.splitlines()[0])
        pin = ready["fingerprint"]
        peer = Client(net, "%s-client-%d" % (RUN, ip), client, ip, tls)
        p = peer.run(server_ip, "state", ["--target-netid", ready["netId"], "--target-port", "851", "--tls-ca", None,
                                          "--tls-fingerprint", ("0" if pin[0] != "0" else "1") + pin[1:] if change else pin])
        events, bad = observed(name, lambda e: judge_target(rid, net_id(ip), e, refuses_early(rid, client, target)))
        bad = judge_client(rid, client, p.returncode, json.loads(p.stdout), rid.startswith("fingerprint.tls-"), target) or bad
        results.add(rid, roles, "fail" if bad else "pass", start,
                    "%s; exit %d: %s; target: %s" % (bad, p.returncode, p.stdout.strip()[:400], events) if bad else None)
        peer.stop()
        docker("rm", "-f", name, check=False)


def advertised(caps):
    """The pairs of SECURE_PAIRS as the adapters declare them."""
    able = lambda role, mode: [a for a in caps if mode in caps[a].get("secureAds", {}).get(role, [])]  # noqa: E731
    return {"shared-ca": {(c, s) for s in able("server", "shared-ca") for c in able("client", "shared-ca")},
            "fingerprint": {(c, s) for s in able("testTarget", "fingerprint") for c in able("client", "fingerprint")}}


def secure_problems(rows, caps, cases, differences, recorded, tested=None):
    """What keeps the results from being complete: pairs, cases and known differences that are missing or too many, and
    cases with another outcome than without TLS (recorded: {case: {"client > server": outcome}}). With caps None, what the
    adapters declare is not looked at: the run did that. tested is for a run with GATE: its pairs, in place of
    SECURE_PAIRS, which are what the adapters declare. Nothing is recorded for them without TLS."""
    for mode, pairs in advertised(caps).items() if caps is not None and tested is None else ():
        for p in sorted(pairs ^ set(SECURE_PAIRS[mode])):
            yield "%s > %s, %s: %s" % (*p, mode, "declared, and not in SECURE_PAIRS" if p in pairs else "no longer declared")
    of = lambda r: (r["roles"]["client"], r["roles"]["server"])  # noqa: E731
    wanted_pairs = SECURE_PAIRS if tested is None else tested
    ours = {p for pairs in wanted_pairs.values() for p in pairs}
    yield from ("%s: a pair that is not tested" % r["id"] for r in rows if of(r) not in ours)
    for mode, wanted in (("shared-ca", [*cases, *SHARED_CA]), ("fingerprint", list(FINGERPRINT))):
        yield from functionality.incomplete([r for r in rows if of(r) in wanted_pairs[mode]], wanted, wanted_pairs[mode])
    found = {(*k.split(" > "), rid): o for rid, v in functionality.digest({"implementations": [], "results": rows})["cases"].items() for k, o in v.items()}
    for client, server, rid, *_ in differences:
        if (client, server) in ours and found.get((client, server, rid)) != "known-difference":
            yield "%s, %s > %s: a known difference that was not seen" % (rid, client, server)
    for (c, s, rid), outcome in sorted(found.items()) if tested is None else ():
        if rid in cases and outcome != recorded.get(rid, {}).get("%s > %s" % (c, s)):
            yield "%s, %s > %s: %s, and %s without TLS" % (rid, c, s, outcome, recorded.get(rid, {}).get("%s > %s" % (c, s)))


def secure(adapters):
    needed = {a for pairs in SECURE_PAIRS.values() for p in pairs for a in p}
    if needed - set(adapters) and not GATE:
        raise SystemExit("secure needs %s" % ", ".join(sorted(needed)))
    caps = {a: capabilities(a) for a in adapters}
    results = Results("secure")
    known, cases = table("known-differences.tsv", 6), table("cases.tsv", 4)
    recorded = json.loads((ROOT / "docs" / "functionality" / "results.json").read_text())["cases"]
    pairs, targets, tested = SECURE_PAIRS["shared-ca"], SECURE_PAIRS["fingerprint"], None
    if GATE:  # every pair with it that the adapters declare
        tested = {mode: sorted(gated(declared)) for mode, declared in advertised(caps).items()}
        pairs, targets = tested["shared-ca"], tested["fingerprint"]
        promised("secure", pairs + targets, adapters)
    (ROOT / "reports").mkdir(exist_ok=True)
    with Network(RUN) as net, concurrent.futures.ThreadPoolExecutor(min(6, os.cpu_count() or 4)) as pool, \
            tempfile.TemporaryDirectory(dir=ROOT / "reports") as tls:
        every = range(2 * len(pairs) + len(targets))
        certificates.make(tls, {"server": [net.prefix + str(SERVER_IP + n) for n in every], "client": [net.prefix + str(CLIENT_IP + n) for n in every]})
        jobs, n = {}, 0
        for c, s in pairs:
            jobs[pool.submit(pair, net, results, caps, c, s, n, cases, known, BASELINE, tls)] = (c, s)
            jobs[pool.submit(shared_ca, net, results, c, s, n + 1, tls)] = (c, s)
            n += 2
        for c, s in targets:
            jobs[pool.submit(fingerprints, net, results, c, s, n, tls)] = (c, s)
            n += 1
        broken = [(jobs[job], str(job.exception())) for job in concurrent.futures.as_completed(jobs) if job.exception()]
    problems = list(secure_problems(results.rows, caps, [c[0] for c in cases], table("secure-differences.tsv", 5), recorded, tested))
    for (c, s), why in broken + [(("all", "all"), p) for p in problems]:
        results.add("harness", {"client": c, "server": s}, "infra-error", time.monotonic(), why)
    return results.finish(caps, floor=20 * len(pairs) + 5 * len(targets))


# ---- mqtt --------------------------------------------------------------------

BROKER_IP, RELAY_IP = 2, 3
MQTT_SERVER = "beckhoff-dotnet-mqtt"
RELAY = "relay"  # in the roles of a result: the two did not talk to each other, so it shows no direct interoperability
MQTT_CLIENTS = {"beckhoff-dotnet-mqtt": False, "aioads": True}  # and whether the relay is between the two
MQTT_FIXTURES = ("baseline", "types")
MQTT_CASES = ("mqtt.direct", "mqtt.other-network", "mqtt.no-device", "mqtt.no-broker", "mqtt.broker-restart", "mqtt.server-restart")
# Beckhoff's packages answer on <network>/<NetID>/ams, and do not retain their document. aioads listens for answers on
# <network>/<NetID>/ams/res only, and takes no device whose document it has not seen. Each works with others, and not with
# the other one. So this program, with the MQTT client of aioads, joins two networks: it repeats the documents, retained,
# and the messages as they are, those for a client on ams/res.
MQTT_RELAY = r"""
import asyncio, sys, gmqtt
host, clients, pairs = sys.argv[1], set(sys.argv[2].split(",")), dict(p.split("=") for p in sys.argv[3].split(","))
back = {b: a for a, b in pairs.items()}
async def main():
    client = gmqtt.Client("relay")
    def message(_, topic, payload, qos, properties):
        net, who, kind = topic.split("/", 2)
        if kind == "info" and net in pairs and who not in clients:
            client.publish(pairs[net] + "/" + topic.split("/", 1)[1], payload, retain=True)
        elif kind == "ams" and net in pairs and who in clients:
            client.publish("%s/%s/ams/res" % (pairs[net], who), payload)
        elif kind == "ams" and net in back and who not in clients:
            client.publish("%s/%s/ams" % (back[net], who), payload)
    client.on_message = message
    await client.connect(host)
    for topic in [*pairs, *back]:
        client.subscribe(topic + "/#")
    await asyncio.sleep(0.5)
    print("ready", flush=True)
    await asyncio.Event().wait()
asyncio.run(main())
"""


def broker_image():
    """The broker of versions.yaml, from the registry that the images are built from."""
    entry = re.search(r'^  mosquitto:\n(?:    .*\n)*?    image: "([^"]+)"', (ROOT / "versions.yaml").read_text(), re.M)
    return "%s/%s" % (os.environ.get("BASE_REGISTRY", "docker.io/library"), entry.group(1))


def wait_for(name, text, limit=60):
    deadline = time.monotonic() + limit
    while text not in (p := docker("logs", name)).stdout + p.stderr:
        if docker("inspect", "-f", "{{.State.Running}}", name).stdout.strip() != "true" or time.monotonic() > deadline:
            raise RuntimeError("%s does not get ready: %s" % (name, (p.stdout + p.stderr)[-500:]))
        time.sleep(0.1)


def start_broker(net, name, ip, folder):
    (Path(folder) / "mosquitto.conf").write_text("listener 1883\nallow_anonymous true\npersistence false\n")
    docker("run", "-d", "--name", name, "--read-only", "--user", "1883:1883", "--network", net.name, "--ip", net.prefix + str(ip),
           "--volume", "%s/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro" % folder, "--entrypoint", "mosquitto", broker_image(),
           "-c", "/mosquitto/config/mosquitto.conf", timeout=300)
    wait_for(name, " running")
    return "%s%d:1883" % (net.prefix, ip)


def mqtt_cases(net, results, client, server, n, folder):
    """What the tables do not have, at a broker of its own. A client that the server does not answer has its cases for that."""
    ip, server_ip, broker_ip = CLIENT_IP + n, SERVER_IP + n, SERVER_IP + n + 50
    roles, broker = {"client": client, "server": server}, "%s-broker-%d" % (RUN, n)
    mqtt = (start_broker(net, broker, broker_ip, folder), "Net")
    name = start_server(net, server, server_ip, [], mqtt=mqtt)
    peer = Client(net, "%s-client-%d" % (RUN, ip), client, ip, mqtt=mqtt)
    # What is known of the server of the release: a client that listens on ams/res has no answer of it, and it makes no
    # new connection to a broker that was away. Another server has to answer, and to come back.
    right, beckhoff = {"adsState": DOC["adsState"], "deviceState": DOC["deviceState"]}, server == MQTT_SERVER
    silent = beckhoff and MQTT_CLIENTS.get(client, False)

    def ask(*args):
        p = peer.run(server_ip, "state", ["--timeout-ms", "2000", *args])
        return p, mismatch((0, right, None), "state", client, p.returncode, p.stdout)

    def case(rid, status, *args):
        start, (p, bad) = time.monotonic(), ask(*args)
        if status:
            bad = mismatch((status, None, None), "state", client, p.returncode, p.stdout)
        results.add(rid, roles, "fail" if bad else "pass", start, bad)

    def difference(rid, start, name, p):
        bad = mismatch((EXIT["timeout"], None, None), "state", client, p.returncode, p.stdout)
        waiver = {"id": name + client, "scope": "client@" + client, "evidence": interop_result.evidence(str(ROOT), "docs/COMPATIBILITY.md#ads-over-mqtt"), "reproduced": not bad}
        results.waivers[waiver["id"]] = waiver
        results.add(rid, roles, "fail" if bad else "known-difference", start, bad or "timeout", None if bad else waiver["id"])

    start, (p, bad) = time.monotonic(), ask()
    if silent:
        difference("mqtt.direct", start, "answers-on-ams.", p)
    else:
        results.add("mqtt.direct", roles, "fail" if bad else "pass", start, bad)
    case("mqtt.other-network", EXIT["timeout"], "--mqtt-network", "Other")
    case("mqtt.no-device", EXIT["timeout"], "--target-netid", "192.0.2.250.1.1")
    case("mqtt.no-broker", EXIT["connect-failed"], "--mqtt", "%s%d:1884" % (net.prefix, broker_ip))
    start = time.monotonic()
    if silent:
        results.add("mqtt.broker-restart", roles, "not-tested", start, "dependency: mqtt.direct has no answer")
        results.add("mqtt.server-restart", roles, "not-tested", start, "dependency: mqtt.direct has no answer")
    else:
        # The packages make no new connection to a broker that was away, so the server is lost until somebody starts it again.
        docker("restart", "-t", "5", broker)
        time.sleep(20)
        if beckhoff:
            difference("mqtt.broker-restart", start, "no-reconnect.", ask()[0])
        else:
            results.add("mqtt.broker-restart", roles, "fail" if (bad := ask()[1]) else "pass", start, bad)
        start = time.monotonic()
        docker("restart", "-t", "5", name)
        while (bad := ask()[1]) and time.monotonic() < start + 30:
            time.sleep(0.5)
        results.add("mqtt.server-restart", roles, "fail" if bad else "pass", start, bad)
    peer.stop()
    docker("rm", "-f", name, broker, check=False)


def mqtt_suites():
    """The tables for ADS over MQTT. error.refused is about TCP to the device;
    mqtt.no-broker is what there is in its place."""
    return [([c for c in table(name, 4) if c[0] != "error.refused"], fx) for name, fx in SUITES if fx.name in MQTT_FIXTURES]


def mqtt_recorded():
    return json.loads((ROOT / "docs" / "functionality" / "mqtt.json").read_text())["cases"]


def mqtt_ways():
    """(client, what is between it and the server, its cases): the tables run directly or through the relay, and never both."""
    tables = [c[0] for table_, _ in mqtt_suites() for c in table_]
    for client, relayed in MQTT_CLIENTS.items():
        yield client, None, [*([] if relayed else tables), *MQTT_CASES]
        if relayed:
            yield client, RELAY, tables


def mqtt_problems(rows, recorded=None):
    """What keeps the results from being complete, and the outcomes that are not the recorded ones."""
    way, ways = lambda r: (r["roles"]["client"], r["roles"].get("through")), list(mqtt_ways())
    for client, through, cases in ways:
        yield from functionality.incomplete([r for r in rows if way(r) == (client, through)], cases, [(client, MQTT_SERVER)])
    yield from ("%s: no such pair" % r["id"] for r in rows if way(r) not in [w[:2] for w in ways])
    old, known = mqtt_recorded() if recorded is None else recorded, table("mqtt-differences.tsv", 6)
    races = {r["id"].partition(".")[2]: r for r in rows if "through" not in r["roles"] and is_race(known, r["roles"]["client"], r["roles"]["server"], r["id"].partition(".")[2])}
    for case, r in races.items():
        if r["outcome"] in functionality.RAN and " of %d attempts" % ATTEMPTS not in r.get("reason", ""):
            yield "%s: a race, and nothing says how often each answer came" % case
    for case, pairs in functionality.digest({"implementations": [], "results": rows})["cases"].items():
        for p, outcome in pairs.items():
            if case in races and p == "%s > %s" % (races[case]["roles"]["client"], races[case]["roles"]["server"]) and outcome in functionality.RAN:
                continue  # either answer is right, and the row says how often each came
            if outcome != old.get(case, {}).get(p):
                yield "%s, %s: %s, and %s is recorded" % (case, p, outcome, old.get(case, {}).get(p, "nothing"))


def mqtt_gate(adapters):
    """With GATE: every pair with that adapter that the adapters declare, all of them directly, and nothing of what is
    recorded. Its server has to answer every client on the topic that the client listens on, so there is no relay."""
    caps = {a: capabilities(a) for a in adapters}
    results, known = Results("mqtt"), table("mqtt-differences.tsv", 6)
    able = lambda role: [a for a in adapters if role in caps[a].get("mqtt", [])]  # noqa: E731
    pairs = gated([(c, s) for s in able("server") for c in able("client")])
    promised("mqtt", pairs, adapters)
    (ROOT / "reports").mkdir(exist_ok=True)
    with Network(RUN) as net, concurrent.futures.ThreadPoolExecutor(min(6, os.cpu_count() or 4)) as pool, \
            tempfile.TemporaryDirectory(dir=ROOT / "reports") as folder:
        os.chmod(folder, 0o755)
        address = start_broker(net, RUN + "-broker", BROKER_IP, folder)
        plan = [(c, s, cases, fx) for c, s in pairs for cases, fx in mqtt_suites() if fx.name in caps[s].get("fixtures", ["baseline"])]
        jobs = {pool.submit(pair, net, results, caps, c, s, n, cases, known, fx, None, (address, "S%d" % n)): (c, s) for n, (c, s, cases, fx) in enumerate(plan)}
        for i, (c, s) in enumerate(pairs):
            jobs[pool.submit(mqtt_cases, net, results, c, s, len(plan) + i, folder)] = (c, s)
        broken = [(jobs[job], str(job.exception())) for job in concurrent.futures.as_completed(jobs) if job.exception()]
    problems = []
    for c, s in pairs:
        wanted = [case[0] for cases, fx in mqtt_suites() if fx.name in caps[s].get("fixtures", ["baseline"]) for case in cases] + list(MQTT_CASES)
        rows = [r for r in results.rows if (r["roles"]["client"], r["roles"]["server"]) == (c, s)]
        problems += functionality.incomplete(rows, wanted, [(c, s)])
        print("%s > %s: %s" % (c, s, ", ".join("%d %s" % (n, o) for o in interop_result.OUTCOMES if (n := [r["outcome"] for r in rows].count(o)))))
    for (c, s), why in broken + [(("all", "all"), p) for p in problems]:
        results.add("harness", {"client": c, "server": s}, "infra-error", time.monotonic(), why)
    return results.finish(caps, floor=60 * len(pairs))


def mqtt(adapters):
    if GATE:
        return mqtt_gate(adapters)
    if set(adapters) != MQTT_CLIENTS.keys() | {MQTT_SERVER}:
        raise SystemExit("mqtt needs %s" % ", ".join(sorted(MQTT_CLIENTS.keys() | {MQTT_SERVER})))
    caps = {a: capabilities(a) for a in adapters}
    results, known, server = Results("mqtt"), table("mqtt-differences.tsv", 6), MQTT_SERVER
    declared = {(a, role) for a in caps for role in caps[a].get("mqtt", [])}
    problems = ["%s %s: declared, and not tested, or the other way round" % d
                for d in declared ^ ({(a, "client") for a in MQTT_CLIENTS} | {(server, "server")})]
    if set(caps[server]["fixtures"]) != set(MQTT_FIXTURES):
        problems.append("%s has other fixtures than MQTT_FIXTURES" % server)
    (ROOT / "reports").mkdir(exist_ok=True)
    with Network(RUN) as net, concurrent.futures.ThreadPoolExecutor(min(6, os.cpu_count() or 4)) as pool, \
            tempfile.TemporaryDirectory(dir=ROOT / "reports") as folder:
        os.chmod(folder, 0o755)
        address = start_broker(net, RUN + "-broker", BROKER_IP, folder)
        plan = [(c, cases, fx, relayed) for c, relayed in MQTT_CLIENTS.items() for cases, fx in mqtt_suites()]
        relayed = [n for n, p in enumerate(plan) if p[3]]
        docker("run", "-d", "--name", RUN + "-relay", "--read-only", "--network", net.name, "--ip", net.prefix + str(RELAY_IP), "--entrypoint", "python3",
               image("aioads"), "-c", MQTT_RELAY, address.partition(":")[0], ",".join(net_id(CLIENT_IP + n) for n in relayed), ",".join("S%d=C%d" % (n, n) for n in relayed))
        wait_for(RUN + "-relay", "ready")
        jobs = {pool.submit(pair, net, results, caps, c, server, n, cases, known, fx, None, (address, "S%d" % n), "C%d" % n if between else None): (c, server)
                for n, (c, cases, fx, between) in enumerate(plan)}
        for i, c in enumerate(MQTT_CLIENTS):
            jobs[pool.submit(mqtt_cases, net, results, c, server, len(plan) + i, folder)] = (c, server)
        broken = [(jobs[job], str(job.exception())) for job in concurrent.futures.as_completed(jobs) if job.exception()]
    if os.environ.get("RECORD"):
        doc = functionality.digest({"implementations": [], "results": results.rows})["cases"]
        (ROOT / "docs" / "functionality" / "mqtt.json").write_text(json.dumps({"schemaVersion": "1.0", "cases": doc}, indent=1) + "\n")
    problems += mqtt_problems(results.rows)
    for c, through, _ in mqtt_ways():
        rows = [r["outcome"] for r in results.rows if (r["roles"]["client"], r["roles"].get("through")) == (c, through)]
        print("%s > %s, %s: %s" % (c, server, through or "direct", ", ".join("%d %s" % (rows.count(o), o) for o in interop_result.OUTCOMES if o in rows)))
    for (c, s), why in broken + [(("all", "all"), p) for p in problems]:
        results.add("harness", {"client": c, "server": s}, "infra-error", time.monotonic(), why)
    return results.finish(caps, floor=60 * len(MQTT_CLIENTS))


# ---- smoke -------------------------------------------------------------------

ADDRESS = ["--host", "127.0.0.1", "--target-netid", "192.0.2.1.1.1", "--target-port", "25000", "--local-netid", "192.0.2.2.1.1"]
def version_problem(p, adapter, version):
    """docs/CONTAINER_CONTRACT.md, "Commands without a device": one line, the name of the adapter, the version of its image."""
    if p.returncode != 0 or p.stdout.count("\n") != 1 or p.stdout.split()[:2] != [adapter, version]:
        return "exit %d, %r: want exit 0 and one line that starts with %s %s" % (p.returncode, p.stdout[:200], adapter, version)
    return None


def unknown_fixture_problem(p):
    """The same section: exit 1, and nothing on stdout."""
    if p.returncode != 1 or p.stdout:
        return "exit %d, %r on stdout: want exit 1 and nothing" % (p.returncode, p.stdout[:200])
    return None


USAGE = {
    "usage.command": ["nonsense"],
    "usage.operation": ["client", "nonsense"],
    "usage.missing-flag": ["client", "state"],
    "usage.unknown-flag": ["client", "state", *ADDRESS, "--nonsense", "1"],
    "usage.missing-value": ["client", "state", *ADDRESS, "--port"],
    "usage.number": ["client", "read", *ADDRESS, "--symbol", "Main.int1", "--length", "0"],
    "usage.hex": ["client", "write", *ADDRESS, "--symbol", "Main.int1", "--data", "0x1"],
    "usage.netid": ["client", "state", *ADDRESS[:-1], "192.0.2.2"],
    "usage.netid-part": ["client", "state", *ADDRESS[:-1], "192.0.2.2.1.256"],
}


LOCAL = ["client", "state", "--local-router", "127.0.0.1:48900", "--target-netid", "192.0.2.1.1.1", "--target-port", "25000"]
# Each of these alone, with a value that is right elsewhere: the router of the machine knows the way.
ALONE = [("host", "127.0.0.1"), ("port", "48898"), ("local-netid", "192.0.2.2.1.1"), ("tls-cert", "/none.pem"), ("tls-ca", "/none.pem"),
         ("tls-fingerprint", "00" * 32), ("tls-user", "a"), ("tls-password", "b")]
PIN = ["--tls-cert", "/none.pem", "--tls-fingerprint", "00" * 32]


OVER_MQTT = ["--mqtt", "127.0.0.1:1883", "--mqtt-network", "Net"]


def mqtt_usage(caps):
    """What an adapter for ADS over MQTT refuses, and what the others refuse of it."""
    if "mqtt" not in caps:
        if "state" in caps["clientOperations"]:
            yield "usage.no-mqtt", ["client", "state", *OVER_MQTT, *ADDRESS[2:]]
        return
    if "tcp" in caps:
        yield "usage.network-without-mqtt", ["client", "state", *ADDRESS, *OVER_MQTT[2:]]
    else:
        yield "usage.mqtt-only", ["client", "state", *ADDRESS]
    yield "usage.mqtt-with-host", ["client", "state", *OVER_MQTT, *ADDRESS]
    yield "usage.mqtt-without-network", ["client", "state", *OVER_MQTT[:2], *ADDRESS[2:]]
    yield "usage.mqtt-address", ["client", "state", "--mqtt", "nonsense", *OVER_MQTT[2:], *ADDRESS[2:]]
    yield "usage.mqtt-network", ["client", "state", *OVER_MQTT[:3], "Net/#", *ADDRESS[2:]]
    if caps["roles"]["server"]:
        if "tcp" not in caps:
            yield "usage.server-mqtt-only", ["server"]
        yield "usage.server-mqtt-with-port", ["server", *OVER_MQTT, "--port", "48898"]


def new_usage(caps):
    """What the flags of contract 1.8 refuse. An adapter without a feature does not know its flags."""
    local, login = caps.get("localRouter", {}), "login" in caps.get("secureAds", {})
    if "state" in caps["clientOperations"]:
        yield "usage.local-router-address", ["nonsense" if a == "127.0.0.1:48900" else a for a in LOCAL]
        if "client" not in local:
            yield "usage.no-local-router", LOCAL
        else:
            for flag, value in ALONE:
                yield "usage.local-router-with-%s" % flag, [*LOCAL, "--" + flag, value]
        if local.get("client") and "unix" not in local["client"]:
            yield "usage.no-local-socket", ["unix:/none" if a == "127.0.0.1:48900" else a for a in LOCAL]
        yield "usage.login-without-password", ["client", "state", *ADDRESS, *(PIN if login else []), "--tls-user", "a"]
        yield "usage.login-without-tls", ["client", "state", *ADDRESS, "--tls-user", "a", "--tls-password", "b"]
    if caps["roles"]["server"]:
        yield "usage.server-local-router", ["server", "--local-router", "nonsense"]
        yield "usage.server-ads-port", ["server", "--ads-port", "25000"]


def datagram(invoke, count, *tags):
    """An identify request on UDP that says it has count tags."""
    head = struct.pack("<III6sHI", 0x71146603, invoke, 1, bytes((192, 0, 2, 2, 1, 1)), 10000, count)
    return head + b"".join(struct.pack("<HH", tag, size) + value for tag, size, value in tags)


# No server may answer these, or end on them. The last number is the invoke ID.
MALFORMED = [
    datagram(1, 0xFFFFFFFF),  # more tags than any datagram has
    datagram(2, 1),
    datagram(3, 0, (5, 2, b"a\0")),
    datagram(4, 2, (5, 2, b"a\0")),
    datagram(5, 1, (5, 200, b"a\0")),
    datagram(6, 1)[:20],
]


def malformed_datagrams(name):
    """Sends MALFORMED and a request that is right on one socket: the first answer is to that one."""
    sends = "".join("printf '%s' >&3; " % "".join("\\x%02x" % b for b in d) for d in [*MALFORMED, datagram(77, 0)])
    script = "exec 3<>/dev/udp/127.0.0.1/48899; %s timeout 5 dd bs=2048 count=1 status=none <&3 | od -An -v -tx1" % sends
    p = docker("exec", name, "bash", "-c", script, check=False)
    answer = bytes.fromhex("".join(p.stdout.split()))
    if len(answer) < 12:
        return "no answer after malformed datagrams: %s" % (p.stderr.strip() or docker("logs", name).stderr.strip())[-300:]
    invoke, service = struct.unpack_from("<II", answer, 4)
    return (invoke, service) != (77, 0x80000001) and "answered the malformed datagram %d (service 0x%x)" % (invoke, service)


# The transports of the contract, in the order in which smoke checks them: ADS over TCP, Secure ADS, ADS over MQTT,
# and the router for the programs of its machine over TCP and over a Unix socket.
TRANSPORTS = ("tcp", "tls", "mqtt", "local-tcp", "local-unix")
# The one request of a lifecycle check: every client and every server here has it.
REQUEST = ("read-raw", "at:Main.lreal1 --length 8", "data:Main.lreal1")


def transports(caps, role):
    """The transports that an adapter declares for a role ("client", "server"), in the order of TRANSPORTS. An adapter
    with ADS over MQTT has ADS over TCP only when it says so, and one that is a router is a server for its programs."""
    if not (caps["roles"]["server"] if role == "server" else caps["clientOperations"]):
        return []
    found = ["tcp"] if "mqtt" not in caps or caps.get("tcp") else []
    found += ["tls"] if caps.get("secureAds", {}).get(role) else []
    found += ["mqtt"] if role in caps.get("mqtt", []) else []
    found += ["local-" + channel for channel in caps.get("localRouter", {}).get("router" if role == "server" else "client", [])]
    return [t for t in TRANSPORTS if t in found]


def lifecycle_ips(n):
    """(server, client) addresses of the lifecycle check of adapter n for each transport: no two checks share one."""
    return {t: (150 + 10 * n + 2 * i, 151 + 10 * n + 2 * i) for i, t in enumerate(TRANSPORTS)}


def lifecycle_problem(health, request, code, seconds, events):
    """Why a server did not get through its life on one transport: healthy, one request answered, an orderly end on
    SIGTERM, and the two events of the contract around it. A connection of Secure ADS has an event of its own."""
    if health != "healthy":
        return "health is %s" % health
    if request:
        return "the request: %s" % request
    if code != "0" or seconds > 10:
        return "SIGTERM: exit %s after %.0f s" % (code, seconds)
    rest = [e for e in events if e != "connection"]
    return rest != ["ready", "stopped"] and "events are %s" % events


def lifecycle(net, adapter, caps, transport, n, broker, tls):
    """Starts the server of an adapter on one transport, waits until it is healthy, asks it one thing over that
    transport with the client of the same adapter, and stops it. Returns (problem, note): the note says that nobody
    asked, when the adapter has no client for the transport."""
    ip, client_ip = lifecycle_ips(n)[transport]
    name, volume, peer = "%s-server-%d" % (RUN, ip), "%s-life-%d" % (RUN, ip), None
    operation, args, want = REQUEST[0], arguments(REQUEST[1]), expected(REQUEST[2])
    asks = transport in transports(caps, "client") and operation in caps["clientOperations"] and operation in caps["serverOperations"]
    try:
        if transport.startswith("local-"):
            address = LOCAL_TCP if transport == "local-tcp" else "unix:" + LOCAL_SOCKET
            shared = ["--read-only", "--volume", volume + ":/run/ads-interop"]
            docker("run", "-d", "--name", name, *shared, "--network", net.name, "--ip", net.prefix + str(ip), image(adapter), "server",
                   *(["--local-socket", LOCAL_SOCKET] if transport == "local-unix" else []))
            ask = lambda: docker("run", "--rm", *shared, "--network", "container:" + name, image(adapter), "client", operation, "--local-router", address,  # noqa: E731
                                 "--target-netid", DOC["netId"], "--target-port", str(DOC["adsPort"]), *args, check=False)
        else:
            mqtt = (broker, "Smoke%d" % n) if transport == "mqtt" else None  # a NetID is there once in a network, and every server has that of the fixture
            start_server(net, adapter, ip, [client_ip], tls=tls if transport == "tls" else None, mqtt=mqtt)
            if asks:
                peer = Client(net, "%s-client-%d" % (RUN, client_ip), adapter, client_ip, tls if transport == "tls" else None, mqtt)
            ask = lambda: peer.run(ip, operation, args)  # noqa: E731
        deadline = time.monotonic() + 60
        while (health := docker("inspect", "-f", "{{.State.Health.Status}}", name).stdout.strip()) != "healthy" and time.monotonic() < deadline:
            time.sleep(0.5)
        request = None
        if asks and health == "healthy":
            p = ask()
            request = mismatch(want, operation, adapter, p.returncode, p.stdout)
        start = time.monotonic()
        docker("stop", "-t", "15", name)
        code = docker("inspect", "-f", "{{.State.ExitCode}}", name).stdout.strip()
        events = [json.loads(line)["event"] for line in docker("logs", name).stdout.splitlines()]
        return lifecycle_problem(health, request, code, time.monotonic() - start, events), None if asks else "no request: %s has no client for %s" % (adapter, transport)
    finally:
        if peer:
            peer.stop()
        docker("rm", "-f", name, check=False)
        docker("volume", "rm", "-f", volume, check=False)


def smoke_one(net, results, adapter, n, broker, tls=None):
    roles = {"adapter": adapter}

    def case(rid, problem):
        start = time.monotonic()
        try:
            bad = problem()
        except (RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
            bad = "%s: %s" % (type(e).__name__, e)
        results.add(rid, roles, "fail" if bad else "pass", start, bad)

    def run(*args):
        return docker("run", "--rm", "--read-only", "--network", "none", image(adapter), *args, check=False)

    def shell(script):
        return docker("run", "--rm", "--entrypoint", "sh", image(adapter), "-c", script).stdout.strip()

    caps = capabilities(adapter)
    case("capabilities.document", lambda: schema_error("ads-capabilities.schema.json", caps) or
         (caps["adapter"] != adapter and "names itself %s" % caps["adapter"]))
    case("version.output", lambda: version_problem(run("version"), adapter, caps.get("adapterVersion")))
    case("fixture.output", lambda: run("print-fixture").stdout != (ROOT / "fixtures/baseline/fixture.json").read_text() and "another fixture")
    case("fixture.unknown", lambda: unknown_fixture_problem(run("print-fixture", "nonsense")))
    case("image.user", lambda: shell("id -u") != "10001" and "does not run as 10001")
    case("image.licenses", lambda: shell("test -s /licenses/ads-interop/LICENSE && ls /licenses | wc -l") in ("", "0", "1") and "no licences in /licenses")
    for rid, args in USAGE.items():
        if rid not in ("usage.command", "usage.operation") and args[1] not in caps["clientOperations"]:
            if "identify" not in caps["clientOperations"] or args[1] != "state":
                continue  # an operation is unsupported, whatever its flags
            args = ["client", "identify", *args[2:]]
        if "mqtt" in caps and "tcp" not in caps and "--host" in args:
            args = [*args[:2], *OVER_MQTT, *args[args.index("--host") + 2:]]
        def usage(args=args):
            p = run(*args)
            return (p.returncode != 2 or p.stdout) and "want exit 2 and nothing on stdout, got %d %r" % (p.returncode, p.stdout[:200])
        case(rid, usage)
    for rid, args in [*new_usage(caps), *mqtt_usage(caps)]:
        case(rid, lambda args=args: (p := run(*args)) and (p.returncode != 2 or p.stdout) and "want exit 2 and nothing on stdout, got %d %r" % (p.returncode, p.stdout[:200]))
    for operation in sorted(({"tool", "log-messages", "switch-route"} | {c[1] for c in sum((table(name, 4) for name, _ in SUITES), [])}) - set(caps["clientOperations"])):
        case("unsupported." + operation, lambda o=operation: mismatch((3, None, None), o, adapter, *(lambda p: (p.returncode, p.stdout))(run("client", o))))
    if not caps["roles"]["server"]:
        case("unsupported.server", lambda: run("server").returncode != 3 and "want exit 3")
        return

    # Once for every transport that the server declares, each a case of its own with the transport in its name.
    for transport in transports(caps, "server"):
        start = time.monotonic()
        try:
            bad, note = lifecycle(net, adapter, caps, transport, n, broker, tls)
        except (RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
            bad, note = "%s: %s" % (type(e).__name__, e), None
        results.add("server.%s.lifecycle" % transport, roles, "fail" if bad else "pass", start, bad or note)
    if "identify" in caps["serverOperations"]:
        case("server.malformed-datagrams", lambda: malformed_datagrams(start_server(net, adapter, CLIENT_IP + 20 + n, [])))

    # Every fixture starts on each transport that has a device of its own: over TCP, and at a broker.
    for transport in (t for t in transports(caps, "server") if t in ("tcp", "mqtt")):
        def fixtures(mqtt=(broker, "Fixtures%d" % n) if transport == "mqtt" else None):
            for name in caps.get("fixtures", ["baseline"]):
                docker("rm", "-f", start_server(net, adapter, CLIENT_IP + n, [], "--fixture", name, mqtt=mqtt))
        case("server.%s.fixtures" % transport, fixtures)
    case("server.usage", lambda: run("server", "--route", "nonsense").returncode != 2 and "want exit 2")
    case("server.unknown-fixture", lambda: run("server", "--fixture", "nonsense").returncode != 2 and "want exit 2")


LOCAL_TCP, LOCAL_SOCKET = "127.0.0.1:48900", "/run/ads-interop/ams.sock"


def local_router(net, results, caps, host, channel, n):
    """The programs that can register at the router of an adapter, in its network and with its /run/ads-interop."""
    volume, address = "%s-local-%d" % (RUN, n), LOCAL_TCP if channel == "tcp" else "unix:" + LOCAL_SOCKET
    name, shared = "%s-router-%d" % (RUN, n), ["--read-only", "--volume", volume + ":/run/ads-interop"]
    started, known = [name], table("known-differences.tsv", 6)

    def start(server, *args, network):
        docker("run", "-d", "--name", server, *shared, "--network", network, *args)
        deadline = time.monotonic() + 60
        while '"ready"' not in docker("logs", server).stdout:
            if docker("inspect", "-f", "{{.State.Running}}", server).stdout.strip() != "true" or time.monotonic() > deadline:
                raise RuntimeError("%s does not get ready: %s" % (server, docker("logs", server).stderr[-500:]))
            time.sleep(0.1)

    def client(adapter, port, operation, *args):
        p = docker("run", "--rm", *shared, "--network", "container:" + name, image(adapter), "client", operation, "--local-router", address,
                   "--target-netid", DOC["netId"], "--target-port", str(port), *args, check=False)
        return p.returncode, p.stdout

    try:
        start(name, image(host), "server", *(["--local-socket", LOCAL_SOCKET] if channel == "unix" else []), network=net.name)
        ports = {host: DOC["adsPort"]}
        for i, a in enumerate(a for a in caps if channel in caps[a].get("localRouter", {}).get("server", [])):
            started.append("%s-program-%d-%d" % (RUN, n, i))
            ports["%s, registered" % a] = 26000 + i
            start(started[-1], image(a), "server", "--local-router", address, "--ads-port", str(26000 + i), network="container:" + name)
        for a in (a for a in caps if channel in caps[a].get("localRouter", {}).get("client", [])):
            for server, port in ports.items():
                for operation, args, want in LOCAL_STEPS:
                    begin, (status, out) = time.monotonic(), client(a, port, operation, *args)
                    rid, roles = "local-router.%s-%s" % (channel, operation), {"client": a, "server": server}
                    if status >= 125:
                        results.add(rid, roles, "infra-error", begin, "docker exit %d" % status)
                        continue
                    # What a client cannot read from this server without a router, it cannot read with one.
                    difference = next((k for k in known if k[:3] == [a, host, "notify\\.change"]), None) if operation == "notify" else None
                    judge(results, rid, roles, begin, (0, want, None), difference, operation, status, out)
    finally:
        for server in reversed(started):
            docker("rm", "-f", server, check=False)
        docker("volume", "rm", "-f", volume, check=False)


LOCAL_STEPS = [
    ("state", [], {"adsState": 5, "deviceState": 0}),
    ("write", ["--symbol", "Main.watched", "--data", "0102"], {}),
    ("read", ["--symbol", "Main.watched", "--length", "2"], {"data": "0102"}),
    ("notify", ["--symbol", "Main.watched", "--data", "0304"], {"samples": ["0102", "0304"]}),
]


def services(net, results, caps, n):
    """The operations for the services of the system. No server here has these services, so this shows that
    each operation runs and says what went wrong; a consumer's server shows the rest."""
    server, ip = "beckhoff-dotnet", SERVER_IP + n
    tools = [a for a in caps if "tool" in caps[a]["clientOperations"]]
    logs = [a for a in caps if "log-messages" in caps[a]["clientOperations"]]
    routes = [a for a in caps if "switch-route" in caps[a]["clientOperations"]]
    if not tools + logs + routes:
        return
    ips = {a: CLIENT_IP + n + i for i, a in enumerate(tools + logs + routes)}
    start_server(net, server, ip, ips.values(), "--fixture", "files")

    def case(rid, adapter, operation, args, want):
        start, client = time.monotonic(), Client(net, "%s-services-%s" % (RUN, adapter), adapter, ips[adapter])
        try:
            p = client.run(ip, operation, args)
            bad = want(p.returncode, json.loads(p.stdout) if p.stdout else None)
            if p.stdout:
                bad = bad or schema_error("ads-result.schema.json", json.loads(p.stdout))
        except (RuntimeError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
            bad = "%s: %s" % (type(e).__name__, e)
        finally:
            client.stop()
        results.add(rid, {"client": adapter, "server": server}, "fail" if bad else "pass", start, bad)

    def ran(code, output, messages=""):
        def check(status, doc):
            r = doc and doc["result"]
            good = status == 0 and (r["exitCode"] == 0) == (code == 0) and bytes.fromhex(r["output"]) == output and messages in r["messages"]
            return not good and "got %d %s" % (status, doc)
        return check

    for a in tools:
        case("tool.state", a, "tool", ["--", "state"], ran(0, b"5\n"))
        case("tool.input", a, "tool", ["--target-port", "10000", "--data", "0d0aff", "--", "file", "write", "\\data\\a b.bin"], ran(0, b""))
        case("tool.output", a, "tool", ["--target-port", "10000", "--", "file", "read", "\\data\\a b.bin"], ran(0, b"\r\n\xff"))
        case("tool.refused", a, "tool", ["--target-port", "30", "--", "license", "systemid"], ran(1, b"", "failed with: 0x"))
        case("tool.no-command", a, "tool", [], lambda status, doc: (status != 2 or doc) and "want exit 2 and no document")
        case("tool.no-connection", a, "tool", ["--port", "9", "--", "state"], lambda status, doc: status != 6 and "got %d %s" % (status, doc))
    for a in logs:
        # No message comes. A client that reads the answer of the router to its subscription has that: no such port.
        case("log.no-logger", a, "log-messages", ["--target-port", "100", "--count", "1", "--timeout-ms", "1000"],
             lambda status, doc: status != 4 and (status != 1 or doc["error"]["adsError"] != 6) and "got %d %s" % (status, doc))

    for a in routes:
        args = ["--target-port", "10000", "--route", "MQTT:broker.example:Net", "--switch"]
        # The request arrives, and this server has no such service.
        case("route.no-service", a, "switch-route", [*args, "1"], lambda status, doc: (status != 1 or not doc["error"]["adsError"]) and "got %d %s" % (status, doc))
        case("route.no-such-switch", a, "switch-route", [*args, "5"], lambda status, doc: (status != 2 or doc) and "want exit 2 and no document")


def smoke(adapters):
    results = Results("smoke")
    caps = {a: capabilities(a) for a in adapters}
    (ROOT / "reports").mkdir(exist_ok=True)
    with Network(RUN) as net, concurrent.futures.ThreadPoolExecutor(4) as pool, tempfile.TemporaryDirectory(dir=ROOT / "reports") as folder:
        os.chmod(folder, 0o755)
        broker = start_broker(net, RUN + "-broker", BROKER_IP, folder) if any("mqtt" in c for c in caps.values()) else None
        tls = None
        secured = [lifecycle_ips(n)["tls"] for n, a in enumerate(adapters) if "tls" in transports(caps[a], "server")]
        if secured:
            tls = str(Path(folder) / "tls")
            certificates.make(tls, {"server": [net.prefix + str(s) for s, _ in secured], "client": [net.prefix + str(c) for _, c in secured]})
        for job in [pool.submit(smoke_one, net, results, a, n, broker, tls) for n, a in enumerate(adapters)]:
            job.result()
        services(net, results, caps, len(adapters))
        routers = [(a, channel) for a in caps for channel in caps[a].get("localRouter", {}).get("router", [])]
        for job in [pool.submit(local_router, net, results, caps, a, channel, n) for n, (a, channel) in enumerate(routers)]:
            job.result()
    return results.finish(caps, floor=15 * len(adapters))


def main(argv):
    if len(argv) < 2 or argv[0] not in ("smoke", "matrix", "secure", "mqtt"):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        import jsonschema  # noqa: F401
    except ImportError:
        if os.environ.get("REQUIRE_SCHEMA"):
            raise SystemExit("REQUIRE_SCHEMA is set, but there is no jsonschema package")
        print("note: no jsonschema package, documents are not checked against schemas/")
    if GATE and GATE not in argv[1:]:
        raise SystemExit("GATE is %s, which is not among the adapters" % GATE)
    return {"smoke": smoke, "matrix": matrix, "secure": secure, "mqtt": mqtt}[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
