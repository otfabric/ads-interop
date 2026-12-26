#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of the encoder of scripts/fixture.py, against bytes written out by
hand, and of how scripts/selftest.py reads cases and judges answers."""

import json
import re
import time
import unittest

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


if __name__ == "__main__":
    unittest.main()
