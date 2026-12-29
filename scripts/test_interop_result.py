#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of the verdict of scripts/interop_result.py: python3 -m unittest discover -s scripts"""

import copy
import unittest

import interop_result as ir

try:
    import jsonschema  # noqa: F401
    HAVE_SCHEMA = True
except ImportError:
    HAVE_SCHEMA = False


def result(outcome, **kw):
    r = {"id": "suite.scenario", "suite": "suite", "roles": {"client": "a", "server": "b"},
         "outcome": outcome, "durationMs": 1}
    if outcome != "pass":
        r["reason"] = "why"
    r.update(kw)
    return r


def doc(*results, **kw):
    d = {"schemaVersion": "1.0", "repository": "otfabric/example", "gitSha": "abcdef0",
         "startedAt": "2026-10-30T00:00:00Z", "finishedAt": "2026-10-30T00:00:01Z",
         "host": {"os": "linux", "arch": "x86_64"}, "implementations": [{"name": "a", "version": "1"}],
         "reproduce": "make", "results": list(results)}
    d.update(kw)
    d["summary"] = ir.summarize(d["results"])
    return d


class Verdict(unittest.TestCase):
    def test_a_pass_passes(self):
        self.assertEqual(ir.problems(doc(result("pass"))), [])

    def test_zero_passes_fail(self):
        for d in (doc(), doc(result("unsupported"), result("not-tested")),
                  doc(result("known-difference", waiver="w"), waivers=[{"id": "w", "evidence": "https://e", "reproduced": True}])):
            self.assertTrue(ir.problems(d), d["results"])

    def test_floor(self):
        self.assertTrue(ir.problems(doc(result("pass")), floor=2))

    def test_fail_and_infra_error_fail(self):
        self.assertTrue(ir.problems(doc(result("pass"), result("fail"))))
        self.assertTrue(ir.problems(doc(result("pass"), result("infra-error"))))

    def test_gate_covers_only_its_implementation(self):
        third_party = doc(result("pass"), result("fail"), gate="sut")
        self.assertEqual(ir.problems(third_party), [])
        gated = doc(result("pass"), result("fail", roles={"client": "sut"}), gate="sut")
        self.assertTrue(ir.problems(gated))

    def test_stale_waiver_fails_even_with_a_gate(self):
        waivers = [{"id": "w", "evidence": "https://e", "reproduced": False}]
        self.assertTrue(ir.problems(doc(result("pass"), waivers=waivers)))
        self.assertTrue(ir.problems(doc(result("pass"), waivers=waivers, gate="sut")))

    def test_summary_counts_every_outcome(self):
        d = doc(*[result(o) for o in ir.OUTCOMES])
        self.assertEqual(set(d["summary"].values()), {1})
        self.assertEqual(set(d["summary"]), set(ir.OUTCOMES))

    def test_the_four_categories(self):
        """Every outcome is in exactly one, and a test without a result is a failure."""
        self.assertEqual(sorted(ir.CATEGORIES.values()), sorted(ir.OUTCOMES))
        a = {"pass": 3, "fail": 0, "unsupported": 1, "not-tested": 1, "known-difference": 1, "infra-error": 0}
        b = {**dict.fromkeys(ir.OUTCOMES, 0), "infra-error": 1, "fail": 1}
        self.assertEqual(ir.categories(b), {"Passed": 0, "Documented difference": 0, "Unsupported": 0, "Not tested": 0, "Failed": 1, "Infrastructure error": 1})
        self.assertEqual(ir.category_table({"one": a}),
                         ["| | Cases | Passed | Documented difference | Unsupported | Not tested | Failed | Infrastructure error |", "|---|---:|---:|---:|---:|---:|---:|---:|",
                          "| one | 6 | 3 | 1 | 1 | 1 | 0 | 0 |",
                          "| Share | 100.00 % | 50.00 % | 16.67 % | 16.67 % | 16.67 % | 0.00 % | 0.00 % |", "", "4 cases were exercised, and 75.00 % of them passed without a documented difference."])
        both = ir.category_table({"one": a, "two": b})
        self.assertEqual(both[4:6], ["| **Total** | 8 | 3 | 1 | 1 | 1 | 1 | 1 |", "| Share | 100.00 % | 37.50 % | 12.50 % | 12.50 % | 12.50 % | 12.50 % | 12.50 % |"])
        nothing = ir.category_table({"none": dict.fromkeys(ir.OUTCOMES, 0)})
        self.assertEqual(nothing[-1], "0 cases were exercised, and - of them passed without a documented difference.")

    def test_schema_accepts_and_rejects(self):
        good = doc(result("pass"), result("known-difference", waiver="w"),
                   waivers=[{"id": "w", "evidence": "https://example.com/x", "reproduced": True}])
        self.assertEqual(ir.schema_errors(good), [])
        try:
            import jsonschema  # noqa: F401
        except ImportError:
            self.skipTest("jsonschema is not installed")
        bad = copy.deepcopy(good)
        bad["results"][0]["id"] = "A display string"
        self.assertTrue(ir.schema_errors(bad))


def engine(name, own=False, client=None, server=None):
    return {"client": client or name, "server": server or name, "own": own}


class EvidenceClass(unittest.TestCase):
    """By the pair and the engine that each side declares, not by the name of an adapter."""

    ENGINES = {"ours": engine("E", own=True), "cli": engine("E"), "ref": engine("R"), "other": engine("S"),
               "binding": engine("binding", client="R"), "half": engine("half", client="E")}

    def classes(self, *roles, engines=None):
        rows = ir.classify([result("pass", roles=r) for r in roles], self.ENGINES if engines is None else engines)
        return [r.get("evidenceClass") for r in rows]

    def test_the_same_engine_on_both_sides(self):
        self.assertEqual(self.classes({"client": "ours", "server": "ours"}, {"adapter": "ours"}, {"client": "ours", "through": "relay", "server": "ours"},
                                      {"client": "ours", "server": "ours, registered"}), ["internal"] * 4)

    def test_a_wrapper_around_our_engine(self):
        # Another name, the same engine: no independent verification of it, in either role and alone.
        self.assertEqual(self.classes({"client": "cli", "server": "ours"}, {"client": "ours", "server": "cli"}, {"client": "cli", "server": "cli"}, {"adapter": "cli"}),
                         ["internal"] * 4)
        # One that wraps it as client only: internal as client, and another engine as server.
        self.assertEqual(self.classes({"client": "half", "server": "ours"}, {"client": "ours", "server": "half"}, {"adapter": "half"}), ["internal", "independent", "independent"])

    def test_different_engines(self):
        self.assertEqual(self.classes({"client": "ours", "server": "ref"}, {"client": "ref", "server": "ours"}, {"client": "ref", "through": "relay", "server": "ours"},
                                      {"client": "ours", "server": "ref, registered"}, {"client": "binding", "server": "ours"}, {"client": "ours", "server": "unknown"}),
                         ["independent"] * 6)

    def test_no_own_implementation(self):
        # References among each other get nothing, also two with the same engine: that is theirs to judge elsewhere.
        self.assertEqual(self.classes({"client": "ref", "server": "other"}, {"client": "binding", "server": "ref"}, {"adapter": "ref"}, {"client": "ref", "server": "ref"}), [None] * 4)
        # Without an entry of ours nothing is marked, and a mark that no longer holds goes.
        rows = ir.classify([result("pass", roles={"client": "ours", "server": "ref"})], self.ENGINES)
        self.assertEqual(rows[0]["evidenceClass"], "independent")
        ir.classify(rows, {"ours": engine("E"), "ref": engine("R")})
        self.assertNotIn("evidenceClass", rows[0])
        self.assertEqual(ir.by_class(rows), {})

    def test_counts(self):
        rows = ir.classify([result("pass", roles=r) for r in ({"client": "ours", "server": "ref"}, {"client": "cli", "server": "ours"}, {"client": "ref", "server": "other"})], self.ENGINES)
        self.assertEqual({k: v["pass"] for k, v in ir.by_class(rows).items()}, {"independent": 1, "internal": 1})

    @unittest.skipUnless(HAVE_SCHEMA, "no jsonschema package")
    def test_the_schema_has_the_field_and_does_not_need_it(self):
        rows = ir.classify([result("pass", roles={"client": "ours", "server": "ref"}), result("pass", roles={"client": "ours", "server": "ours"}), result("pass")], self.ENGINES)
        self.assertEqual(ir.schema_errors(doc(*rows)), [])
        self.assertEqual(ir.schema_errors(doc(result("pass"))), [])
        self.assertTrue(ir.schema_errors(doc({**result("pass"), "evidenceClass": "reference"})))


class Evidence(unittest.TestCase):
    def test_a_url_stays_and_a_document_gets_one(self):
        self.assertEqual(ir.evidence(".", "https://example.com/issues/1", "abc"), "https://example.com/issues/1")
        self.assertEqual(ir.evidence(".", "docs/COMPATIBILITY.md#ads-over-mqtt", "0123abc"),
                         "https://github.com/otfabric/ads-interop/blob/0123abc/docs/COMPATIBILITY.md#ads-over-mqtt")


if __name__ == "__main__":
    unittest.main()
