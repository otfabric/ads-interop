#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of the encoder of scripts/fixture.py, against bytes written out by
hand, and of how scripts/selftest.py reads cases and judges answers."""

import json
import os
import subprocess
import re
import tempfile
import time
import unittest
from pathlib import Path

import fixture
import selftest
import transactions

TYPES = {
    "S": {"name": "S", "kind": "struct", "members": [{"name": "a", "type": "BOOL"}, {"name": "b", "type": "INT"}, {"name": "c", "type": "BYTE"}]},
    "E": {"name": "E", "kind": "enum", "base": "DINT", "values": {"x": 7}},
    "T": {"name": "T", "kind": "alias", "base": "S"},
}


class Encoder(unittest.TestCase):
    def test_bytes(self):
        for name, value, want in [
            ("BOOL", True, "01"), ("SINT", -5, "fb"), ("INT", -2, "feff"), ("UDINT", 4000000000, "00286bee"),
            ("REAL", 1.5, "0000c03f"), ("LREAL", -0.25, "000000000000d0bf"), ("STRING(3)", "ab", "61620000"),
            ("WSTRING(2)", "€", "ac2000000000"), ("ARRAY [1..2] OF INT", [1, 256], "01000001"), ("E", 7, "07000000"),
            ("ARRAY [0..1,-1..0] OF BYTE", [[1, 2], [3, 4]], "01020304"), ("ULINT", 2**64 - 1, "ff" * 8), ("TIME", 1500, "dc050000"),
            ("T", {"a": True, "b": 2, "c": 3}, "010002000300"),  # padding inside and at the end
        ]:
            self.assertEqual(fixture.encode(TYPES, name, value).hex(), want, name)

    def test_refused(self):
        for name, value in [("STRING(2)", "abc"), ("ARRAY [0..1] OF INT", [1]), ("E", 8), ("S", {"a": True})]:
            with self.assertRaises(ValueError, msg=name):
                fixture.encode(TYPES, name, value)


def answer(result=None, error=None, operation="read"):
    return json.dumps({"schemaVersion": "1.0", "adapter": "a", "operation": operation, "ok": error is None, "result": result, "error": error})


class Judge(unittest.TestCase):
    def test_match(self):
        self.assertIsNone(selftest.mismatch((0, {"data": "01"}, None), "read", "a", 0, answer({"data": "01"})))
        error = {"code": "ads-error", "adsError": 1808, "message": "no"}
        self.assertIsNone(selftest.mismatch((1, None, 1808), "read", "a", 1, answer(error=error)))

    def judged(self, difference, status, stdout, want=(0, {}, None), operation="write"):
        results = selftest.Results("smoke")
        reproduced = selftest.judge(results, "x.y", {"client": "a", "server": "b"}, 0, want, difference, operation, status, stdout)
        return results.rows[0]["outcome"], reproduced

    def test_judge(self):
        """Every suite takes an answer for right only when all of it is, also where it differs in a known way."""
        good = answer({}, operation="write")
        self.assertEqual(self.judged(None, 0, good), ("pass", False))
        for status, out in [(0, ""), (0, answer({})), (0, good.replace('"a"', '"b"')), (1, good), (0, answer({"data": "01"}, operation="write"))]:
            self.assertEqual(self.judged(None, status, out), ("fail", False), out)
        known = ["a", "b", "x", "timeout", "why", "https://example.com"]
        late = answer(error={"code": "timeout", "adsError": None, "message": "no"}, operation="write")
        self.assertEqual(self.judged(known, 4, late), ("known-difference", True))
        for status, out in [(0, late), (1, late), (4, ""), (4, late.replace('"write"', '"read"')), (4, late.replace('"a"', '"b"')), (0, good)]:
            self.assertEqual(self.judged(known, status, out), ("fail", False), out)

    def test_race(self):
        """A race may give either answer, and the row says how often each came. Any other answer is a failure."""
        def reply(status, out=""):
            return subprocess.CompletedProcess([], status, out)
        good, wrong = reply(0, answer({"data": "01"})), reply(0, answer({"data": "02"}))
        lost = reply(4, answer(error={"code": "timeout", "adsError": None, "message": "no"}))
        back, not_back = reply(0, answer({}, operation="write")), reply(4, answer(error={"code": "timeout", "adsError": None, "message": "no"}, operation="write"))
        twice = reply(0, answer({"data": "0101"}))
        differences = [["a", "b", "x", "timeout", "first-sample-before-the-handle", "https://example.com"],
                       ["a", "b", "x", '{"data": "0101"}', "first-sample-twice", "https://example.com"]]
        counts = "the expected answer in %d of 5 attempts, first-sample-before-the-handle in %d, first-sample-twice in %d"
        for write, answers, outcome, reason in [
            (back, [lost] * 5, "known-difference", counts % (0, 5, 0)),
            (back, [twice, good, lost, good, good], "known-difference", counts % (3, 1, 1)),
            (back, [good, good, twice, good, good], "known-difference", counts % (4, 0, 1)),
            (back, [good, lost, good, good, lost], "known-difference", counts % (3, 2, 0)),
            (back, [good] * 5, "pass", counts % (5, 0, 0)),
            (back, [good, lost, wrong], "fail", "attempt 3: .+"),
            (back, [good, reply(1, "")], "fail", "attempt 2: .+"),
            (not_back, [good], "fail", "attempt 2, the value before it: .+"),
        ]:
            results, calls, left = selftest.Results("mqtt"), [], list(answers)

            def run(operation, args):
                calls.append(operation)
                return write if operation == "write" else left.pop(0)
            seen = selftest.race(results, "x.y", {"client": "a", "server": "b"}, 0, run, "read", [], (0, {"data": "01"}, None), differences)
            row = results.rows[0]
            self.assertEqual((row["outcome"], seen, "waiver" in row, bool(results.waivers)), (outcome, *[outcome == "known-difference"] * 3))
            self.assertEqual({w.partition(".")[0] for w in results.waivers}, {d[4] for d in differences if outcome == "known-difference" and not reason.endswith("%s in 0" % d[4]) and "%s in 0," % d[4] not in reason})
            self.assertRegex(row["reason"], "^%s$" % reason)
            self.assertEqual((calls, left), ((["read", "write"] * 5)[:len(calls)], []))

    def test_mismatch(self):
        error = {"code": "ads-error", "adsError": 1808, "message": "no"}
        for want, status, out in [
            ((0, {"data": "01"}, None), 0, answer({"data": "02"})),
            ((0, {"data": "01"}, None), 1, answer({"data": "01"})),  # the exit status contradicts the document
            ((1, None, 1793), 1, answer(error=error)),
            ((4, None, None), 4, answer(error=error)),               # the code contradicts the exit status
            ((0, {"data": "01"}, None), 0, ""),
            ((0, {"data": "01"}, None), 0, answer({"data": "01"}, operation="state")),
        ]:
            self.assertIsNotNone(selftest.mismatch(want, "read", "a", status, out), out)

    def test_identify_nulls(self):
        full = {"netId": "192.0.2.10.1.1", "name": "x", "version": {"major": 3, "minor": 1, "build": 4024}}
        for adapter, gone, good in [
            ("ads-rs", (), True), ("ads-rs", ("name",), False), ("ads-rs", ("version",), False),
            ("adslib", ("name", "version"), True), ("adslib", ("name", "version", "netId"), False), ("adslib", (), False),
            ("ads-async", ("version",), True), ("ads-async", ("name", "version"), False),
        ]:
            doc = json.loads(answer({**full, **dict.fromkeys(gone)}, operation="identify"))
            bad = selftest.mismatch((0, full, None), "identify", adapter, 0, json.dumps({**doc, "adapter": adapter}))
            self.assertEqual(bad is None, good, (adapter, gone, bad))

    def test_decoded_values(self):
        types = {"S": {"kind": "struct", "members": [{"name": "r", "type": "REAL"}, {"name": "l", "type": "LREAL"}]}}
        for typ, one, other, same in [
            ("REAL", 0.1, 0.10000000149011612, True), ("LREAL", 0.1, 0.10000000149011612, False), ("LREAL", 1, 1.0, True),
            ("REAL", 1e300, 1.0, False), ("LINT", 2**63 - 1, 2.0**63, False), ("BOOL", True, 1, False), ("REAL", True, 1.0, False),
            ("ARRAY [0..1] OF REAL", [0.1, 1], [0.10000000149011612, 1.0], True),
            ("S", {"r": 0.1, "l": 2}, {"r": 0.10000000149011612, "l": 2.0}, True),
        ]:
            a, b = (json.dumps(selftest.canonical(types, typ, v)) for v in (one, other))
            self.assertEqual(a == b, same, (typ, one, other))

    def test_time_stamps(self):
        now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        for stamps, good in [([now + "Z", now + ".5Z"], True), ([now + ".5Z", now + ".4Z"], False), (["1601-01-01T00:00:00Z"], False), ([None], False)]:
            got = selftest.timed([{"data": "", "timestamp": s} for s in stamps])
            self.assertEqual(all(s["timestamp"] == "now" for s in got), good, stamps)

    def test_fields_not_given(self):
        doc = {"types": [{"name": "a", "members": [{"size": 1, "type": "x"}]}]}
        self.assertEqual(selftest.without(doc, "types.members.size"), {"types": [{"name": "a", "members": [{"size": None, "type": "x"}]}]})
        self.assertEqual(selftest.without(doc, "types.nothing"), doc)

    def test_a_boolean_is_not_a_number(self):
        self.assertIsNotNone(selftest.mismatch((0, {"value": True}, None), "read-value", "a", 0, answer({"value": 1}, operation="read-value")))


class Transactions(unittest.TestCase):
    def test_layout(self):
        """The offsets in docs/TRANSACTIONS.md, written out by hand."""
        for name, size in [("ST_TransactionIdentity", 92), ("ST_TransactionReply", 100), ("ST_TransactionDescription", 52), ("ST_Recipe", 32)]:
            self.assertEqual(fixture.layout(transactions.TYPES, name)[0], size, name)
        identity = {"version": 1, "schema": [2] * 16, "generation": [3] * 16, "id": [4] * 16, "onlineChanges": 5, "timestamp": 6, "digest": [7] * 32}
        self.assertEqual(fixture.encode(transactions.TYPES, "ST_TransactionIdentity", identity).hex(),
                         "01000000" + "02" * 16 + "03" * 16 + "04" * 16 + "05000000" + "06000000" + "07" * 32)
        self.assertEqual(fixture.encode(transactions.TYPES, "ST_Recipe", {"enabled": True, "speed": 100, "ratio": 12.5, "name": "é"}).hex(),
                         "01000000" + "64000000" + "0000000000002940" + "e9" + "00" * 15)

    def test_other_layout(self):
        _, other = fixture.load(transactions.ROOT / "fixtures/transactions-other-layout/fixture.json")
        for name in ("ST_TransactionIdentity", "ST_TransactionReply", "ST_TransactionDescription", "ST_Recipe", "FB_Recipe"):
            self.assertEqual(fixture.layout(other, name), fixture.layout(transactions.TYPES, name))
        self.assertNotEqual(other["ST_TransactionIdentity"]["members"], transactions.TYPES["ST_TransactionIdentity"]["members"])

    def test_every_scenario_is_documented(self):
        text = (transactions.ROOT / "docs/TRANSACTIONS.md").read_text()
        for scenario in transactions.SCENARIOS:
            self.assertIn("`%s`" % transactions.name(scenario).removeprefix("transaction."), text)


class Tables(unittest.TestCase):
    def cases(self):
        return [(row, fx) for name, fx in selftest.SUITES for row in selftest.table(name, 4)]

    def test_every_case_reads(self):
        cases = self.cases()
        self.assertEqual(len({c[0] for c, _ in cases}), len(cases), "an ID is there twice")
        for (rid, operation, args, expectation), fx in cases:
            self.assertRegex(rid, r"^[a-z0-9][a-z0-9._-]*$")
            selftest.arguments(args, fx)
            status, result, _ = selftest.expected(expectation, fx)
            if status == 0 and result is not ... and operation != "subscribe":
                doc = {"schemaVersion": "1.0", "adapter": "a", "operation": operation, "ok": True, "result": result, "error": None}
                self.assertIsNone(selftest.schema_error("ads-result.schema.json", doc), rid)
        self.assertEqual(selftest.table("cases.tsv", 4)[-1][0], "error.timeout")  # it pauses the server

    def test_every_known_difference_is_about_a_case(self):
        ids = [c[0] for c, _ in self.cases()]
        for row in selftest.table("known-differences.tsv", 6):
            self.assertTrue(any(re.fullmatch(row[2], i) for i in ids), row)

    def test_every_field_not_given_is_one(self):
        for adapter, operation, path in selftest.table("not-given.tsv", 3):
            self.assertIn(operation, {c[1] for c, _ in self.cases()})

    def test_arguments(self):
        self.assertEqual(selftest.arguments("--length size:Main.struct1"), ["--length", "16"])
        self.assertEqual(selftest.arguments("at:Main.byte1"), ["--index-group", "16416", "--index-offset", "1"])
        self.assertEqual(selftest.arguments("--items at:Main.byte1,to:Main.sint1=ff,1:0:2"), ["--items", "16416:1:1,16416:2:ff,1:0:2"])
        self.assertEqual(selftest.arguments("--items at:Main.bool1,at:Main.byte1"), ["--items", "16416:0:1,16416:1:1"])



class WhyNotTest(unittest.TestCase):
    def test_reasons(self):
        caps = {"x": {"clientOperations": ["read", "write"]}, "y": {"serverOperations": ["read"]}, "z": {"serverOperations": ["read", "write"], "fixtures": ["types"]}}
        def why(rid, operation, server, not_done=()):
            return selftest.why_not(rid, operation, "x", server, caps, selftest.BASELINE, set(not_done))
        self.assertIsNone(why("a", "read", "y"))
        self.assertEqual(why("a", "call", "y")[0], "unsupported")
        self.assertEqual(why("a", "write", "y"), ("unsupported", "the server of y does not declare write"))
        self.assertEqual(why("a", "read", "z")[0], "not-tested")
        self.assertEqual(why("a-readback-2", "read", "y", ["a"]), ("not-tested", "dependency: a wrote nothing"))


NET, ADSLIB = "beckhoff-dotnet", "adslib"


class SecureComplete(unittest.TestCase):
    """Results of Secure ADS that lack something are no good, whatever the adapters say they can."""

    CAPS = {NET: {"secureAds": {"client": ["shared-ca", "fingerprint"], "server": ["shared-ca"]}},
            ADSLIB: {"secureAds": {"client": ["shared-ca", "fingerprint"], "testTarget": ["fingerprint"]}}, "x": {}}
    DIFFERENCES = [[ADSLIB, NET, "secure.name-of-the-server", "id", "evidence"]]
    RECORDED = {"a": {"%s > %s" % p: "pass" for p in selftest.SECURE_PAIRS["shared-ca"]}}

    def rows(self):
        out = []
        for mode, cases in (("shared-ca", ["a", *selftest.SHARED_CA]), ("fingerprint", selftest.FINGERPRINT)):
            for c, s in selftest.SECURE_PAIRS[mode]:
                for rid in cases:
                    known = [c, s, rid] == self.DIFFERENCES[0][:3]
                    out.append({"id": "secure." + rid, "roles": {"client": c, "server": s}, "outcome": "known-difference" if known else "pass"})
        return out

    def problems(self, rows=None, caps=None, differences=None, recorded=None):
        return list(selftest.secure_problems(self.rows() if rows is None else rows, caps or self.CAPS, ["a"], self.DIFFERENCES if differences is None else differences, recorded or self.RECORDED))

    def test_complete(self):
        self.assertEqual(self.problems(), [])

    def test_capability_lost(self):
        for adapter, role, mode in ((NET, "client", "fingerprint"), (ADSLIB, "client", "fingerprint"), (ADSLIB, "client", "shared-ca"),
                                    (NET, "server", "shared-ca"), (ADSLIB, "testTarget", "fingerprint")):
            caps = json.loads(json.dumps(self.CAPS))
            caps[adapter]["secureAds"][role].remove(mode)
            self.assertTrue(any("no longer declared" in p for p in self.problems(caps=caps)), (adapter, role, mode))
        self.assertTrue(self.problems(caps={**self.CAPS, "x": {"secureAds": {"client": ["fingerprint"]}}}))  # one more to test

    def test_pair_lost(self):
        for pairs in selftest.SECURE_PAIRS.values():
            for c, s in pairs:
                rows = [r for r in self.rows() if r["roles"] != {"client": c, "server": s}]
                self.assertTrue(any("no result" in p for p in self.problems(rows)), (c, s))

    def test_each_case_once(self):
        for i, r in enumerate(self.rows()):
            rows = self.rows()
            self.assertTrue(any("2 results" in p for p in self.problems(rows + [r])), r)
            del rows[i]
            self.assertTrue(any("no result" in p for p in self.problems(rows)), r)
        for extra in ({"id": "secure.b", "roles": {"client": NET, "server": NET}}, {"id": "secure.a", "roles": {"client": "x", "server": NET}}):
            self.assertTrue(self.problems(self.rows() + [{**extra, "outcome": "pass"}]), extra)

    def test_known_difference_not_seen(self):
        rows = self.rows()
        for r in rows:
            r["outcome"] = "pass"
        self.assertTrue(any("was not seen" in p for p in self.problems(rows)))
        self.assertTrue(any("was not seen" in p for p in self.problems(differences=[[NET, ADSLIB, "secure.gone", "id", "evidence"]])))

    def test_other_outcome_than_without_tls(self):
        rows = self.rows()
        rows[0]["outcome"] = "unsupported"
        self.assertEqual(self.problems(rows), ["a, %s > %s: unsupported, and pass without TLS" % (NET, NET)])

    def test_needs_both_adapters(self):
        with self.assertRaises(SystemExit):
            selftest.secure([NET])


class SecureEvidence(unittest.TestCase):
    """A refusal counts when the other side saw it, and for the reason that the case is about."""

    ID = "192.0.2.110.1.1"

    @staticmethod
    def seen(tls="1.2", certificate=True, identified=True, netid=ID, flags=16, source="0.0.0.0.1.1", requests=0):
        return {"tlsVersion": tls, "clientCertificate": certificate, "identified": identified, "netId": netid, "flags": flags, "source": source, "requests": requests}

    @staticmethod
    def router(accepted=False, reason=None, netid=None, certificate=None):
        return {"accepted": accepted, "reason": reason, "netId": netid, "certificate": certificate}

    def test_target(self):
        probe = self.seen("", False, False, "0.0.0.0.1.1", 0)  # an adapter looks whether the port is open
        stranger = self.seen(identified=False, netid="0.0.0.0.1.1", flags=0)
        asks = self.seen(source=self.ID, requests=1)
        for rid, events, good in [
            ("fingerprint.another", [], False), ("fingerprint.another", [probe], False), ("fingerprint.another", [stranger, probe], True),
            ("fingerprint.another", [self.seen()], False), ("fingerprint.another", [stranger, asks], False),
            ("fingerprint.unknown-certificate", [], False), ("fingerprint.unknown-certificate", [probe], False),
            ("fingerprint.unknown-certificate", [stranger], False), ("fingerprint.unknown-certificate", [self.seen(), probe], True),
            ("fingerprint.unknown-certificate", [asks], False), ("fingerprint.unknown-certificate", [self.seen(netid="192.0.2.9.1.1")], False),
            ("fingerprint.not-allowed", [probe], False), ("fingerprint.not-allowed", [self.seen()], True), ("fingerprint.not-allowed", [asks], False),
            ("fingerprint.tls-1.2", [asks], True), ("fingerprint.tls-1.3", [asks], False), ("fingerprint.tls-1.3", [{**asks, "tlsVersion": "1.3"}], True),
            ("fingerprint.tls-1.2", [], False), ("fingerprint.tls-1.2", [self.seen()], False), ("fingerprint.tls-1.2", [{**asks, "requests": 2}], False),
            ("fingerprint.tls-1.2", [{**asks, "source": "192.0.2.9.1.1"}], False), ("fingerprint.tls-1.2", [{**asks, "flags": 0}], False),
            ("fingerprint.tls-1.2", [{**asks, "clientCertificate": False}], False),
        ]:
            self.assertEqual(selftest.judge_target(rid, self.ID, events) is None, good, (rid, events))

    def test_router(self):
        probe = self.router(reason="Secure ADS handshake failed (Received an unexpected EOF or 0 bytes from the transport stream.)!")
        unknown = self.router(reason="Secure ADS connection of '%s' ('x') refused with 'UnknownCert': certificate 'CN=client' not trusted (why)!" % self.ID)
        other = self.router(reason=unknown["reason"].replace(self.ID, "192.0.2.9.1.1"))
        alert = self.router(reason="TLS handshake failed (x / error:0A000418:SSL routines::tlsv1 alert unknown ca)!")
        plain = self.router(reason="TLS handshake failed (Cannot determine the frame size or a corrupted frame was received.)!")
        accepted = self.router(True, None, self.ID, "CN=client")
        for rid, client, events, answered, good in [
            ("secure.trusted", NET, [accepted], True, True), ("secure.trusted", NET, [], True, False), ("secure.trusted", NET, [unknown], True, False),
            ("secure.trusted", NET, [{**accepted, "certificate": "CN=other"}], True, False), ("secure.trusted", NET, [accepted, accepted], True, False),
            ("secure.client-of-another-ca", ADSLIB, [probe, unknown], False, True), ("secure.client-of-another-ca", ADSLIB, [probe], False, False),
            ("secure.client-of-another-ca", NET, [other], False, False), ("secure.client-of-another-ca", NET, [plain], False, False),
            ("secure.client-of-another-ca", NET, [unknown, accepted], False, False), ("secure.client-of-another-ca", NET, [], False, False),
            ("secure.server-of-another-ca", ADSLIB, [alert], False, True), ("secure.server-of-another-ca", ADSLIB, [probe], False, False),
            ("secure.server-of-another-ca", NET, [probe], False, True),  # the client says why, see test_client
            ("secure.server-of-another-ca", NET, [], False, False), ("secure.name-of-the-server", NET, [probe], False, True),
            ("secure.name-of-the-server", ADSLIB, [probe], False, False),  # nothing would show why
            ("secure.without-tls", NET, [plain], False, True), ("secure.without-tls", ADSLIB, [probe], False, False),
        ]:
            self.assertEqual(selftest.judge_router(rid, client, self.ID, events, answered) is None, good, (rid, client, events))

    def test_client(self):
        def said(message):
            return {"ok": False, "result": None, "error": {"code": "timeout", "adsError": None, "message": message}}
        state = {"ok": True, "result": {"adsState": 5, "deviceState": 0}, "error": None}
        pin = said("Timeout. Secure ADS: TLS handshake with 'x' failed (fingerprint mismatch, y)!")
        for rid, client, status, doc, answered, good in [
            ("secure.trusted", NET, 0, state, True, True), ("secure.trusted", NET, 0, {**state, "result": {"adsState": 6, "deviceState": 0}}, True, False),
            ("secure.trusted", NET, 4, said("Timeout."), True, False), ("fingerprint.another", NET, 4, pin, False, True),
            ("fingerprint.another", NET, 4, said("Timeout."), False, False), ("fingerprint.another", ADSLIB, 1, said("error 6"), False, True),
            ("fingerprint.another", ADSLIB, 0, state, False, False), ("fingerprint.another", ADSLIB, 6, said("refused"), False, False),
            ("secure.name-of-the-server", NET, 4, pin, False, False),
        ]:
            self.assertEqual(selftest.judge_client(rid, client, status, doc, answered) is None, good, (rid, client, doc))


class Gate(unittest.TestCase):
    """A run for one adapter that is not of a release: its image, its pairs, and its own tables."""

    OWN = "otfabric"

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(lambda env=dict(os.environ): (os.environ.clear(), os.environ.update(env)))
        self.addCleanup(setattr, selftest, "GATE", selftest.GATE)
        os.environ["GATE_TABLES"] = self.folder.name

    def write(self, name, *rows):
        (Path(self.folder.name) / name).write_text("# a comment\n" + "".join("\t".join(r) + "\n" for r in rows))

    def test_image(self):
        os.environ.pop("ADAPTER_IMAGE_ads_rs", None)
        self.assertEqual(selftest.image("ads-rs"), "%s/ads-interop-ads-rs:%s" % (selftest.REGISTRY, selftest.VERSION))
        os.environ["ADAPTER_IMAGE_ads_rs"] = "example.test/one:two"
        self.assertEqual(selftest.image("ads-rs"), "example.test/one:two")
        self.assertEqual(selftest.image("adslib"), "%s/ads-interop-adslib:%s" % (selftest.REGISTRY, selftest.VERSION))

    def test_pairs(self):
        pairs = [(c, s) for c in (NET, ADSLIB, self.OWN) for s in (NET, self.OWN)]
        self.assertEqual(selftest.gated(pairs), pairs)
        selftest.GATE = self.OWN
        self.assertEqual(selftest.gated(pairs), [(NET, self.OWN), (ADSLIB, self.OWN), (self.OWN, NET), (self.OWN, self.OWN)])

    def test_promised_pairs(self):
        selftest.promised("mqtt", [], [NET])  # a run without GATE has its own tables
        selftest.GATE = self.OWN
        with self.assertRaises(SystemExit):  # no table
            selftest.promised("mqtt", [], [self.OWN, NET])
        self.write("pairs.tsv", ["mqtt", self.OWN, self.OWN], ["mqtt", self.OWN, NET], ["mqtt", self.OWN, ADSLIB], ["matrix", NET, self.OWN])
        selftest.promised("mqtt", [(self.OWN, NET), (self.OWN, self.OWN)], [self.OWN, NET])  # adslib is not in the run
        for pairs, said in (([], "no longer declared"), ([(self.OWN, self.OWN)], "no longer declared"),
                            ([(self.OWN, NET), (self.OWN, self.OWN), (NET, self.OWN)], "not in pairs.tsv")):
            with self.assertRaisesRegex(SystemExit, said):
                selftest.promised("mqtt", pairs, [self.OWN, NET])

    def test_tables(self):
        before = selftest.table("known-differences.tsv", 6)
        row = [self.OWN, NET, "state", "status=1", "an-id", "https://example.test/evidence"]
        self.write("known-differences.tsv", row)
        self.assertEqual(selftest.table("known-differences.tsv", 6), before + [row])
        self.assertEqual(selftest.table("cases.tsv", 4), [r for r in selftest.table("cases.tsv", 4)])  # no such file there
        self.write("known-differences.tsv", row[:5])
        with self.assertRaises(SystemExit):
            selftest.table("known-differences.tsv", 6)
        del os.environ["GATE_TABLES"]
        self.assertEqual(selftest.table("known-differences.tsv", 6), before)

    def test_what_is_said(self):
        case = "secure.client-of-another-ca"
        self.assertIn("UnknownCert", selftest.says("router", case, NET, NET))
        self.assertIsNone(selftest.says("router", case, NET, self.OWN))  # the words of another server are not its words
        self.assertIsNone(selftest.says("client", case, self.OWN, NET))
        self.assertIn("not trusted", selftest.says("client", "secure.server-of-another-ca", NET, self.OWN))  # a client says the same to all
        self.write("secure-says.tsv", ["router", "*", self.OWN, case, "bad certificate"], ["client", self.OWN, "*", case, "refused"])
        self.assertEqual(selftest.says("router", case, ADSLIB, self.OWN), "bad certificate")
        self.assertEqual(selftest.says("client", case, self.OWN, NET), "refused")
        self.assertIn("UnknownCert", selftest.says("router", case, NET, NET))
        self.write("secure-says.tsv", ["router", "*", self.OWN, case])
        with self.assertRaises(SystemExit):
            selftest.says("router", case, NET, self.OWN)

    def test_refusal_by_another_server(self):
        netid, case = SecureEvidence.ID, "secure.client-of-another-ca"
        refused = SecureEvidence.router(reason="tls: bad certificate")
        self.assertIsNotNone(selftest.judge_router(case, NET, netid, [refused], False, self.OWN))  # nothing shows why
        self.write("secure-says.tsv", ["router", "*", self.OWN, case, "bad certificate"])
        self.assertIsNone(selftest.judge_router(case, NET, netid, [refused], False, self.OWN))
        self.assertIsNotNone(selftest.judge_router(case, NET, netid, [SecureEvidence.router(reason="closed")], False, self.OWN))
        self.assertIsNotNone(selftest.judge_router(case, NET, netid, [], False, self.OWN))
        self.assertIsNotNone(selftest.judge_router(case, NET, netid, [refused], False))  # the server of the release says more

    def test_refusal_before_the_certificate(self):
        case, netid = "fingerprint.another", SecureEvidence.ID
        probe = SecureEvidence.seen("", False, False, "0.0.0.0.1.1", 0)
        self.assertFalse(selftest.refuses_early(case, self.OWN, ADSLIB))
        self.assertIsNotNone(selftest.judge_target(case, netid, [probe]))
        self.write("secure-says.tsv", ["client-early", self.OWN, "*", case, "has the fingerprint"])
        self.assertTrue(selftest.refuses_early(case, self.OWN, ADSLIB))
        self.assertFalse(selftest.refuses_early(case, NET, ADSLIB))
        self.assertFalse(selftest.refuses_early("fingerprint.not-allowed", self.OWN, ADSLIB))
        self.assertEqual(selftest.says("client", case, self.OWN, ADSLIB), "has the fingerprint")  # its words are what counts then
        self.assertIsNone(selftest.judge_target(case, netid, [probe], True))
        self.assertIsNotNone(selftest.judge_target(case, netid, [], True))  # it never came
        self.assertIsNotNone(selftest.judge_target(case, netid, [probe, SecureEvidence.seen(source=netid, requests=1)], True))
        self.assertIsNotNone(selftest.judge_target("fingerprint.not-allowed", netid, [probe], True))  # only for that case

    def test_udp_is_not_tested_over_a_connection(self):
        caps = {"x": {"clientOperations": ["identify", "state"]}, "y": {"serverOperations": ["identify", "state"]}}
        ask = lambda operation, connection=None: selftest.why_not("a", operation, "x", "y", caps, selftest.BASELINE, set(), connection)  # noqa: E731
        self.assertIsNone(ask("identify"))
        self.assertIsNone(ask("state", "Secure ADS"))
        self.assertEqual(ask("identify", "Secure ADS")[0], "not-tested")

    def test_scenario_difference(self):
        def run(operation, *flags):
            return 1, {"error": {"adsError": 1796}}
        self.assertEqual(transactions.Bench(run).denied, transactions.ACCESS_DENIED)
        self.assertEqual(transactions.Bench(run, 1796).denied, 1796)

    def test_certificate_not_given(self):
        netid = SecureEvidence.ID
        named, unnamed = SecureEvidence.router(True, None, netid, "CN=client"), SecureEvidence.router(True, None, netid, None)
        self.assertIsNone(selftest.judge_router("secure.trusted", NET, netid, [named], True, self.OWN))
        self.assertIsNotNone(selftest.judge_router("secure.trusted", NET, netid, [unnamed], True, self.OWN))
        self.write("not-given.tsv", [self.OWN, "connection", "certificate"])
        self.assertIsNone(selftest.judge_router("secure.trusted", NET, netid, [unnamed], True, self.OWN))
        self.assertIsNotNone(selftest.judge_router("secure.trusted", NET, netid, [named], True, self.OWN))  # then it is null
        self.assertIsNotNone(selftest.judge_router("secure.trusted", NET, netid, [unnamed], True, NET))
        self.assertIsNotNone(selftest.judge_router("secure.trusted", NET, netid, [{**unnamed, "netId": "192.0.2.9.1.1"}], True, self.OWN))

    def test_secure_pairs_are_the_declared_ones(self):
        tested = {"shared-ca": [(self.OWN, NET), (NET, self.OWN)], "fingerprint": [(self.OWN, ADSLIB)]}
        rows = [{"id": "secure." + rid, "roles": {"client": c, "server": s}, "outcome": "pass"}
                for mode, cases in (("shared-ca", ["a", *selftest.SHARED_CA]), ("fingerprint", selftest.FINGERPRINT)) for c, s in tested[mode] for rid in cases]
        problems = lambda rows, differences=(): list(selftest.secure_problems(rows, {}, ["a"], differences, {}, tested))  # noqa: E731
        self.assertEqual(problems(rows), [])  # nothing is recorded for them without TLS, and nothing is compared
        self.assertTrue(any("no result" in p for p in problems(rows[1:])))
        self.assertTrue(any("not tested" in p for p in problems(rows + [{"id": "secure.a", "roles": {"client": NET, "server": NET}, "outcome": "pass"}])))
        # A known difference of a pair that did not run is not missed; one of a pair that ran is.
        self.assertEqual(problems(rows, [[ADSLIB, NET, "secure.name-of-the-server", "id", "evidence"]]), [])
        self.assertTrue(any("was not seen" in p for p in problems(rows, [[self.OWN, NET, "secure.trusted", "id", "evidence"]])))

    def test_smoke_of_a_server_on_tcp_and_mqtt(self):
        ids = lambda caps: [i for i, _ in selftest.mqtt_usage(caps)]  # noqa: E731
        roles = {"roles": {"client": True, "server": True}, "mqtt": ["client", "server"]}
        self.assertIn("usage.server-mqtt-only", ids(roles))
        self.assertNotIn("usage.server-mqtt-only", ids({**roles, "tcp": True}))  # "server" alone is its server on TCP
        self.assertIn("usage.server-mqtt-with-port", ids({**roles, "tcp": True}))

    def test_needs_the_adapter(self):
        selftest.GATE = self.OWN
        with self.assertRaises(SystemExit):
            selftest.main(["matrix", NET, ADSLIB])


class TransportsOfSmoke(unittest.TestCase):
    """Smoke checks the life of a server once for every transport that it declares, and not over TCP alone."""

    @staticmethod
    def caps(server=True, **more):
        return {"roles": {"client": True, "server": server}, "clientOperations": ["read-raw"], "serverOperations": ["read-raw"] if server else [], **more}

    def test_selection(self):
        both = {"client": ["tcp", "unix"], "server": ["tcp"], "router": ["unix", "tcp"]}
        for caps, server, client in (
                (self.caps(), ["tcp"], ["tcp"]),
                (self.caps(server=False), [], ["tcp"]),
                # ADS over MQTT alone, and with ADS over TCP beside it.
                (self.caps(mqtt=["client", "server"]), ["mqtt"], ["mqtt"]),
                (self.caps(mqtt=["client", "server"], tcp=True), ["tcp", "mqtt"], ["tcp", "mqtt"]),
                (self.caps(mqtt=["client"], tcp=True), ["tcp"], ["tcp", "mqtt"]),
                (self.caps(server=False, mqtt=["client"]), [], ["mqtt"]),
                # Secure ADS in the roles that have a mode, and a test target is no server.
                (self.caps(secureAds={"client": ["shared-ca", "fingerprint"], "server": ["shared-ca"]}), ["tcp", "tls"], ["tcp", "tls"]),
                (self.caps(secureAds={"client": ["fingerprint"], "testTarget": ["fingerprint"], "server": []}), ["tcp"], ["tcp", "tls"]),
                # A router is a server for the programs of its machine; a program at another router is not.
                (self.caps(localRouter=both), ["tcp", "local-tcp", "local-unix"], ["tcp", "local-tcp", "local-unix"]),
                (self.caps(localRouter={"client": ["tcp"], "server": ["tcp"]}), ["tcp"], ["tcp", "local-tcp"]),
                (self.caps(mqtt=["client", "server"], tcp=True, secureAds={"client": ["shared-ca"], "server": ["shared-ca"]}, localRouter=both), list(selftest.TRANSPORTS), list(selftest.TRANSPORTS)),
        ):
            self.assertEqual((selftest.transports(caps, "server"), selftest.transports(caps, "client")), (server, client), caps)
        nothing = {**self.caps(server=False), "clientOperations": []}
        self.assertEqual(selftest.transports(nothing, "client"), [])

    def test_the_adapters_of_this_repository(self):
        """What the documents say that the references declare: docs/CAPABILITIES.md."""
        dotnet = self.caps(secureAds={"client": ["shared-ca"], "server": ["shared-ca"], "login": ["client"]}, localRouter={"client": ["tcp", "unix"], "server": ["tcp", "unix"], "router": ["tcp", "unix"]})
        self.assertEqual(selftest.transports(dotnet, "server"), ["tcp", "tls", "local-tcp", "local-unix"])
        self.assertEqual(selftest.transports(self.caps(mqtt=["client", "server"]), "server"), ["mqtt"])

    def test_every_check_has_addresses_of_its_own(self):
        used = [ip for n in range(10) for pair in selftest.lifecycle_ips(n).values() for ip in pair]
        self.assertEqual(len(used), len(set(used)))
        self.assertEqual(sorted(selftest.lifecycle_ips(0)), sorted(selftest.TRANSPORTS))
        taken = {selftest.BROKER_IP, selftest.RELAY_IP, *range(selftest.SERVER_IP, selftest.SERVER_IP + 21), *range(selftest.CLIENT_IP, selftest.CLIENT_IP + 40)}
        self.assertFalse(taken & set(used))
        self.assertLess(max(used), 255)

    def test_what_a_life_needs(self):
        good = ("healthy", None, "0", 1.0, ["ready", "stopped"])
        self.assertFalse(selftest.lifecycle_problem(*good))
        self.assertFalse(selftest.lifecycle_problem("healthy", None, "0", 1.0, ["ready", "connection", "connection", "stopped"]))
        for want, change in (("health is starting", {0: "starting"}), ("the request: exit 4", {1: "exit 4"}), ("SIGTERM: exit 137", {2: "137"}), ("SIGTERM: exit 0 after 11 s", {3: 11.0}),
                             ("events are ['ready']", {4: ["ready"]}), ("events are", {4: ["ready", "stopped", "stopped"]})):
            self.assertIn(want, selftest.lifecycle_problem(*[change.get(i, v) for i, v in enumerate(good)]))

    def test_the_request_is_one_that_every_side_has(self):
        self.assertEqual(selftest.REQUEST[0], "read-raw")
        self.assertEqual(selftest.expected(selftest.REQUEST[2])[0], 0)
        self.assertIn("--index-group", selftest.arguments(selftest.REQUEST[1]))


class CommandsWithoutADevice(unittest.TestCase):
    """docs/CONTAINER_CONTRACT.md: what version and print-fixture print, and how they end."""

    @staticmethod
    def ran(code, out):
        return subprocess.CompletedProcess([], code, out, "")

    def test_version(self):
        self.assertIsNone(selftest.version_problem(self.ran(0, "adslib v1.2.3 (AdsLib 113)\n"), "adslib", "v1.2.3"))
        for code, out in ((0, "adslib dev (AdsLib 113)\n"), (0, "ads-rs v1.2.3\n"), (0, "adslib v1.2.3\nmore\n"), (0, ""), (2, "adslib v1.2.3\n")):
            self.assertIn("want exit 0", selftest.version_problem(self.ran(code, out), "adslib", "v1.2.3"), (code, out))

    def test_unknown_fixture(self):
        self.assertIsNone(selftest.unknown_fixture_problem(self.ran(1, "")))
        for code, out in ((0, ""), (2, ""), (1, "{}")):
            self.assertIn("want exit 1", selftest.unknown_fixture_problem(self.ran(code, out)), (code, out))


if __name__ == "__main__":
    unittest.main()
