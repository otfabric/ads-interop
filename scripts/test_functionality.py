#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of scripts/functionality.py with a small matrix of its own."""

import json
import pathlib
import tempfile
import unittest

import functionality

YES = {"status": "supported", "access": "high", "api": "f", "evidence": "a:1"}
NO, NA = {"status": "unsupported"}, {"status": "not-applicable"}
GAP = {"kind": "evidence", "why": "w"}
ASPECTS = ["describe", "read", "decode", "encode", "write"]


def implementation(name, wire="own", **cells):
    features = {"a.one": {"client": YES, "server": YES}, "b.int": {"client": {**YES, "aspects": dict.fromkeys(ASPECTS, "supported")}, "server": NO}}
    features.update(cells)
    if name == "own":  # the one without an adapter says why something is not whole
        features = {i: {r: {"gap": GAP, **c} if c["status"] in ("unsupported", "partial", "raw") else c for r, c in f.items()} for i, f in features.items()}
    return {"schemaVersion": "1.0", "implementation": name, "version": "1.0", "revision": None, "language": "C", "wire": wire, "features": features}


class Case(unittest.TestCase):
    def matrix(self, implementations, cases, links="a.one\tone\\..*\tboth\t.*\nb.int\ttwo\tboth\t.*\n", adapters=("x", "y", "z")):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            data = root / "docs" / "functionality"
            (data / "implementations").mkdir(parents=True)
            (root / "tests").mkdir()
            categories = [{"id": "a", "title": "A", "features": [{"id": "a.one", "title": "One", "mechanism": "m", "basis": "observed"}]},
                          {"id": "b", "title": "B", "aspects": ASPECTS, "features": [{"id": "b.int", "title": "Int", "mechanism": "m", "basis": "documented", "source": "https://example.com"}]}]
            (data / "features.json").write_text(json.dumps({"schemaVersion": "1.0", "categories": categories}))
            for doc in implementations:
                (data / "implementations" / (doc["implementation"] + ".json")).write_text(json.dumps(doc))
            (data / "results.json").write_text(json.dumps({"schemaVersion": "1.0", "adapters": dict.fromkeys(adapters, "1.0"), "cases": cases}))
            (root / "tests" / "features.tsv").write_text("# a comment\n" + links)
            (root / "tests" / "known-differences.tsv").write_text("")
            (root / "versions.yaml").write_text("implementations:\n" + "".join('  %s:\n    version: "1.0"\n' % a for a in adapters))
            return functionality.Matrix(root)

    CASES = {"one.a": {"x > y": "pass", "z > x": "pass", "y > y": "pass"}, "one.b": {"x > y": "pass", "y > x": "known-difference"}, "two": {}}

    def test_good(self):
        m = self.matrix([implementation("x"), implementation("y"), implementation("z", wire="x")], self.CASES)
        self.assertEqual(m.problems(), [])
        # z uses the stack of x, y > y is one project, y > x differs.
        self.assertEqual(m.pairs("a.one"), ([("x", "y")], [], [("y", "x")]))
        self.assertEqual(m.tested("a.one", "client"), ["x", "y", "z"])
        page = m.render()["docs/FUNCTIONALITY.md"]
        self.assertIn("| one | 2 | y: x | 1 | none | none | x: y | no |", page)
        self.assertIn("| Int | D R C E W |", page)
        self.assertIn("| int | 1 | none | none | none | none | none | no |", page)

    def test_problems(self):
        good = [implementation(n) for n in "xyz"]
        partial = {"client": {**YES, "status": "partial"}, "server": NO}
        for want, docs, cases, links in [
            ("is unsupported", [implementation("x", **{"a.one": {"client": NO, "server": YES}}), *good[1:]], self.CASES, None),
            ("belongs to no feature", good, {**self.CASES, "three": {}}, None),
            ("no recorded case", good, self.CASES, "a.one\tone\\..*\tboth\t.*\nb.int\ttwo\tboth\t.*\nb.int\tfour\tboth\t.*\n"),
            ("is no feature", good, self.CASES, "a.one\tone\\..*\tboth\t.*\nb.int\ttwo\tboth\t.*\nb.no\ttwo\tboth\t.*\n"),
            ("partial without a note", [implementation("x", **{"a.one": partial}), *good[1:]], self.CASES, None),
            ("raw is what", [implementation("x", **{"a.one": {"client": {**YES, "status": "partial", "access": "low", "note": "n"}, "server": NO}}), *good[1:]], self.CASES, None),
            ("needs the aspects", [implementation("x", **{"b.int": {"client": YES, "server": NO}}), *good[1:]], self.CASES, None),
            ("no implementations/z.json", good[:2], self.CASES, None),
            ("not the pin", [{**good[0], "version": "2.0"}, *good[1:]], self.CASES, None),
            ("is no implementation", [{**good[0], "wire": "nobody"}, *good[1:]], self.CASES, None),
            ("missing", [{**good[0], "features": {}}, *good[1:]], self.CASES, None),
        ]:
            m = self.matrix(docs, cases, *([links] if links else []))
            self.assertTrue(any(want in p for p in m.problems()), (want, m.problems()))

    def test_raw_and_same_stack(self):
        raw = {"client": {**YES, "status": "raw", "access": "low", "note": "n"}, "server": NO}
        m = self.matrix([implementation("x", **{"a.one": raw}), implementation("y"), implementation("z", wire="y")], {"one.a": {"y > y": "pass", "z > y": "pass"}, "one.b": {"y > x": "known-difference"}, "two": {}})
        self.assertEqual(m.problems(), [])
        self.assertEqual(m.metrics("x", "client")[:4], (2, 1, 1, 1))
        self.assertEqual([m.evidence(n, "a.one", "client") for n in "xyz"], ["S", "S X O", "S X O"])
        self.assertIn("| one | 2 | none | none | none | y: y = z | x: y | no |", m.render()["docs/FUNCTIONALITY.md"])

    def test_adapter_code_is_no_support(self):
        cell = {"client": YES, "server": {"status": "unsupported", "adapterCode": True}}
        m = self.matrix([implementation("x"), implementation("y", **{"a.one": cell}), implementation("z")], self.CASES)
        self.assertEqual(m.problems(), [])

    def test_links_of_one_role_and_some_clients(self):
        cell = {"client": YES, "server": NO}
        docs = [implementation("x"), implementation("y", **{"a.one": cell}), implementation("z")]
        cases = {"one.a": {"x > y": "pass"}, "two": {}}
        self.assertTrue(self.matrix(docs, cases).problems())  # y passes as a server
        for links in ("a.one\tone\\..*\tclient\t.*\nb.int\ttwo\tboth\t.*\n", "a.one\tone\\..*\tboth\t(?!x$).*\nb.int\ttwo\tboth\t.*\n"):
            self.assertEqual(self.matrix(docs, cases, links).problems(), [])

    def test_evidence(self):
        m = self.matrix([implementation("x"), implementation("y"), implementation("z", wire="x")], self.CASES)
        self.assertEqual(m.evidence("x", "a.one", "client"), "S X C")
        self.assertEqual(m.evidence("z", "a.one", "client"), "S X O")  # its peer has the same stack
        self.assertEqual(m.evidence("x", "b.int", "server"), "D")

    def test_metrics(self):
        m = self.matrix([implementation("x"), implementation("y"), implementation("z", wire="x")], self.CASES)
        m.capabilities = {"x": {"clientOperations": ["op"], "serverOperations": []}}
        m.operations = {"one.a": ("op", "baseline"), "two": ("other", "baseline")}
        self.assertEqual(m.metrics("x", "client"), (2, 2, 2, 0, 1, {"behaviour": 1}))
        self.assertEqual(m.metrics("x", "server"), (2, 1, 1, 0, 0, {}))  # its one passing client has the same stack, the other differs
        self.assertEqual(m.metrics("z", "client"), (2, 2, 2, 0, 0, {}))

    def test_union(self):
        part = {"client": {**YES, "status": "partial", "note": "n"}, "server": NO}
        raw = {**YES, "status": "raw", "access": "low", "note": "n"}
        docs = [implementation(n, **{"a.one": {"client": YES, "server": {**raw}}}) for n in "xy"] + [implementation("own", **{"a.one": part})]
        page = "\n".join(self.matrix(docs, {}, adapters=("x", "y")).union())
        self.assertIn("| client | 1 | 0 | 1 | 0 | 0 |", page)
        self.assertIn("| server | 0 | 0 | 0 | 0 | 2 |", page)  # raw counts for nobody
        self.assertIn("| a.one | client | part |  | x, y |", page)
        docs[2] = implementation("own")
        self.assertIn("In the server it has these, or parts of them, and no reference has: a.one.", "\n".join(self.matrix(docs, {}, adapters=("x", "y")).union()))

    def test_a_reference_without_cases(self):
        """What it has counts for the union, without its cases. One that is not marked is a product to compare."""
        docs = [implementation(n) if n in "xw" else implementation(n, **{"a.one": {"client": NO, "server": NO}}) for n in "xyzw"]
        docs[0]["features"]["a.one"] = {"client": NO, "server": NO}
        for marked in (False, True):
            m = self.matrix([*docs[:3], {**docs[3], **({"reference": True} if marked else {})}], {"one.a": {}, "two": {}})
            self.assertEqual("w" in m.adapters, marked)
            self.assertNotIn("w", m.results["adapters"])
            page = m.render()["docs/FUNCTIONALITY.md"]
            self.assertIn("| [w](functionality/w.md) | 1.0 | C | its own | %s |" % ("for MQTT" if marked else "no"), page)
            self.assertIn("| At least one reference provides it | %s |" % ("2 of 2 (100 %) | 1 of 2 (50 %)" if marked else "1 of 2 (50 %) | 0 of 2 (0 %)"), page)

    def test_union_of_parts(self):
        """x describes, y reads: together they have both, and one that only describes does not match."""
        def cell(*there):
            return {"client": {**YES, "status": "partial", "note": "n", "aspects": {a: "supported" if a in there else "unsupported" for a in ASPECTS}}, "server": NO}
        for own, how, counts in ((["describe"], ("part", ["read"]), "0 | 0 | 1 | 0 | 0"), (["describe", "read"], ("matches", []), "1 | 0 | 0 | 0 | 0"),
                                 (["describe", "read", "write"], ("exceeds", []), "0 | 1 | 0 | 0 | 0"), ([], ("lacks", ["describe", "read"]), "0 | 0 | 0 | 1 | 0"),
                                 (["write"], ("part", ["describe", "read"]), "0 | 0 | 1 | 0 | 0")):
            docs = [implementation(n, **{"a.one": {"client": NO, "server": NO}, "b.int": c}) for n, c in (("x", cell("describe")), ("y", cell("read")), ("own", cell(*own)))]
            m = self.matrix(docs, {}, adapters=("x", "y"))
            self.assertEqual(m.against("own", "b.int", "client", ["x", "y"]), how)
            *numbers, nobody = counts.split(" | ")
            self.assertIn("| client | %s | %d |" % (" | ".join(numbers), int(nobody) + 1), "\n".join(m.union()))  # and a.one, which nobody has
        self.assertIn("| b.int | client | part | describe, read | x (part), y (part) |", "\n".join(m.union()))

    def test_standing(self):
        """Each category, and a reason for all that is not whole."""
        gap = lambda kind: {"gap": {"kind": kind, "why": "because " + kind}}
        part = {**YES, "status": "partial", "note": "n"}
        for own, theirs, kind in ((YES, YES, "parity"), (YES, part, "parity"), ({**part, **gap("evidence")}, YES, "partial"), ({**NO, **gap("implementable")}, YES, "implementable"),
                                  ({**NO, **gap("evidence")}, NO, "evidence"), ({**NO, **gap("on-purpose")}, NO, "on-purpose"), (YES, NO, "unique"), ({**part, **gap("evidence")}, NO, "unique"),
                                  (YES, {"status": "unverified"}, "unknown")):
            docs = [implementation("x", **{"a.one": {"client": theirs, "server": NO}}), implementation("own", **{"a.one": {"client": own, "server": YES}, "b.int": {"client": NA, "server": NA}})]
            m = self.matrix(docs, {}, adapters=("x",))
            self.assertEqual(m.standing("own")["a.one", "client"], kind)
            page = "\n".join(m.union())
            self.assertIn("**Unique in the server**: a.one.", page)
            if "gap" in own:
                self.assertIn("| a.one | client | %s | because %s | %s |" % ("part" if own["status"] == "partial" else "no", own["gap"]["kind"], "x" if theirs == YES else "none"), page)
        m = self.matrix([implementation("x"), implementation("own", **{"a.one": {"client": NO, "server": {**YES, **gap("evidence")}}})], {}, adapters=("x",))
        del m.implementations["own"]["features"]["a.one"]["client"]["gap"]
        problems = "\n".join(m.implementation_problems("own", m.implementations["own"]))
        self.assertIn("a.one of the client is not whole, and needs a gap with the reason", problems)
        self.assertIn("a.one of the server has a gap that does not belong there", problems)
        m = self.matrix([implementation("x"), implementation("own", wire="x")], {}, adapters=("x",))
        self.assertNotIn("Where own stands", "\n".join(m.union()))  # it says it of the one below it

    def test_incomparable(self):
        part = {**YES, "status": "partial", "note": "n"}
        docs = [implementation("x", **{"a.one": {"client": part, "server": YES}}), implementation("y"), implementation("own", **{"a.one": {"client": part, "server": {"status": "not-applicable"}}})]
        cases = {"one.a": {"y > x": "pass"}, "two": {}}
        docs[1]["features"]["a.one"] = {"client": part, "server": YES}
        m = self.matrix(docs, cases, adapters=("x", "y"))
        self.assertEqual(m.problems(), ["a.one of the client is partial for own and for the references: it needs aspects", "a.one of the server is not-applicable for own, and a reference has it"])
        self.assertIn("| server | 0 | 0 | 0 | 1 | 1 |", "\n".join(m.union()))  # not left out
        # Parts of a feature of its own.
        m.features["a.one"][1]["aspects"] = {"client": ["left", "right"]}
        self.assertTrue(any("needs the aspects left, right" in p for p in m.problems()))
        docs[0]["features"]["a.one"] = {"client": {**part, "aspects": {"left": "supported", "right": "unsupported"}}, "server": YES}
        for d in (docs[1], docs[2]):
            d["features"]["a.one"] = {"client": {**part, "aspects": {"left": "unsupported", "right": "supported"}}, "server": YES}
        docs[2]["features"]["a.one"]["client"]["gap"] = GAP
        m.implementations = {d["implementation"]: d for d in docs}
        self.assertEqual(m.problems(), [])
        self.assertEqual(m.against("own", "a.one", "client", ["x", "y"]), ("part", ["left"]))

    def test_lost_coverage(self):
        m = self.matrix([implementation(n) for n in "xyz"], self.CASES)
        m.previous = {"interopVersion": "0", "cases": {"one.a": {"x > y": "pass", "y > z": "pass"}, "one.b": {"y > x": "known-difference"}, "gone": {"x > y": "pass"}}}
        self.assertEqual(len(list(m.regressions())), 2)
        m.lost = [["y", "z", "one.*", "why"], ["x", ".*", "gone", "why"]]
        self.assertEqual(list(m.regressions()), [])
        m.lost.append(["x", "y", "one.a", "why"])
        self.assertEqual(len(list(m.regressions())), 1)

    def test_compare(self):
        run = {"implementations": [{"name": "x", "version": "1.0"}],
               "results": [{"id": "matrix.one.a", "roles": {"client": "x", "server": "x"}, "outcome": "pass"},
                           {"id": "matrix.two", "roles": {"client": "x", "server": "x"}, "outcome": "unsupported"}]}
        old = functionality.digest(run)
        self.assertEqual(old["cases"], {"one.a": {"x > x": "pass"}, "two": {"x > x": "unsupported"}})
        self.assertEqual(list(functionality.differences(old, old)), [])
        run["results"][0]["outcome"] = "known-difference"
        run["results"].pop()
        self.assertEqual(len(list(functionality.differences(old, functionality.digest(run)))), 3)

    def test_outcomes_that_did_not_run(self):
        rows = [{"id": "matrix." + case, "roles": {"client": "x", "server": "y"}, "outcome": outcome, "reason": reason}
                for case, outcome, reason in (("a", "unsupported", "x does not declare a"), ("a-readback", "not-tested", "dependency: a wrote nothing"), ("b", "not-tested", "fixture: none"))]
        got = functionality.digest({"implementations": [], "results": rows})["cases"]
        self.assertEqual([got[c]["x > y"] for c in ("a", "a-readback", "b")], ["unsupported", "dependency", "not-tested"])

    def test_incomplete(self):
        cases, pairs = ["a", "b"], [("x", "x"), ("x", "y")]
        rows = [{"id": "matrix." + c, "roles": {"client": p[0], "server": p[1]}, "outcome": "unsupported"} for c in cases for p in pairs]
        self.assertEqual(list(functionality.incomplete(rows, cases, pairs)), [])
        for i in range(len(rows)):  # whatever its outcome, each one counts
            self.assertIn("no result", "".join(functionality.incomplete(rows[:i] + rows[i + 1:], cases, pairs)))
            self.assertIn("2 results", "".join(functionality.incomplete(rows + [rows[i]], cases, pairs)))
            # One in place of another keeps the number of rows.
            self.assertEqual(len(list(functionality.incomplete(rows[:i] + rows[i + 1:] + [rows[i - 1]], cases, pairs))), 2)
        self.assertIn("no such", "".join(functionality.incomplete(rows + [{**rows[0], "id": "matrix.c"}], cases, pairs)))
        self.assertIn("lists of cases", "".join(functionality.incomplete(rows, ["a", "a", "b"], pairs)))

    def test_own_results_are_no_evidence(self):
        own = functionality.own_implementations()
        self.assertEqual(own, ["otfabric"])
        # A wrapper around a reference says independent false too, and is recorded: it is in the lists of a release.
        references = [{"name": "x", "upstream": "X", "independent": True}, {"name": "w", "upstream": "W", "independent": False}]
        self.assertEqual(list(functionality.not_evidence({"implementations": references}, own)), [])
        self.assertIn("gate", "".join(functionality.not_evidence({"gate": "x", "implementations": references}, own)))
        bad = list(functionality.not_evidence({"implementations": references + [{"name": "otfabric", "upstream": "Y", "independent": False}]}, own))
        self.assertEqual(len(bad), 1)
        self.assertIn("otfabric (Y) is our own stack", bad[0])
        # Nor is it among the implementations that the pages count as references with an adapter.
        self.assertNotIn("otfabric", functionality.Matrix().adapters)

    def test_engines(self):
        """The engine of each adapter, as versions.yaml declares it: the classes of evidence are derived from it."""
        e = functionality.engines()
        own = [n for n, v in e.items() if v["own"]]
        self.assertEqual(own, functionality.own_implementations())
        self.assertEqual(sorted(n for n in e if n not in own), sorted(set(sum(functionality.order(), []))))
        # A binding has the engine of what it binds, as client only; the packages of one vendor are one engine.
        self.assertEqual(e["pyads"]["client"], e["adslib"]["client"])
        self.assertNotEqual(e["pyads"]["server"], e["pyads"]["client"])
        self.assertEqual(e["beckhoff-dotnet-mqtt"], e["beckhoff-dotnet"])
        # No reference has the engine of our own stack.
        ours = {v[r] for v in e.values() if v["own"] for r in ("client", "server")}
        self.assertFalse(ours & {v[r] for v in e.values() if not v["own"] for r in ("client", "server")})
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "versions.yaml").write_text('implementations:\n  a:\n    upstream: "A lib"\n  b:\n    upstream: "B"\n    engine: "A lib"\n  c:\n    upstream: "C"\n'
                                                     '    engine_client: "A lib"\nown_implementations:\n  ours:\n    upstream: "O"\n')
            self.assertEqual(functionality.engines(pathlib.Path(tmp)), {"a": {"client": "A lib", "server": "A lib", "own": False}, "b": {"client": "A lib", "server": "A lib", "own": False},
                                                                "c": {"client": "A lib", "server": "C", "own": False}, "ours": {"client": "O", "server": "O", "own": True}})

    def test_record_has_every_outcome(self):
        m = functionality.Matrix()
        cases = functionality.every_case(functionality.ROOT)
        self.assertEqual(list(m.gaps(cases)), [])
        del m.results["cases"]["store.list"]["ads-async > pyads"]  # unsupported
        self.assertEqual(list(m.gaps(cases)), ["store.list, ads-async > pyads: no result"])

    def test_level(self):
        docs = [implementation("x"), implementation("y"), implementation("z", wire="x")]
        def level(cases, acknowledged=(), **cell):
            m = self.matrix([implementation("x", **{"a.one": {"client": {**YES, **cell}, "server": YES}}), *docs[1:]], {"two": {}, **cases})
            m.acknowledged = set(acknowledged)
            return m.level("x", "a.one", "client")
        both = {"one.a": {"x > y": "pass"}, "one.b": {"x > y": "pass"}}
        self.assertEqual(level(both), "behaviour")
        self.assertEqual(level(both, ["one.a"]), "behaviour")
        self.assertEqual(level(both, ["one.a", "one.b"]), "exchange")
        self.assertEqual(level(both, status="partial", note="n"), "partial")
        self.assertEqual(level(both, deviation="d"), "deviations")
        for outcome, want in (("known-difference", "deviations"), ("unsupported", "partial"), ("dependency", "partial"), ("not-tested", "partial")):
            self.assertEqual(level({"one.a": {"x > y": "pass"}, "one.b": {"x > y": outcome}}), want)
        # Accepted, and without the effect: a server that ignores WriteControl.
        self.assertEqual(level({"one.a": {"x > y": "pass"}, "one.b": {"x > y": "known-difference"}}, ["one.a"]), "deviations")
        self.assertIsNone(level({"one.a": {"x > x": "pass"}, "one.b": {"x > y": "unsupported"}}))


class Documents(unittest.TestCase):
    """The numbers in documents that people write: generated, or held against the pins."""

    def root(self, readme, evidence="https://example.com/x\n"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        for folder in ("docs/functionality/implementations", "tests", "own/x", ".github/workflows"):
            (root / folder).mkdir(parents=True)
        (root / "docs/functionality/features.json").write_text(json.dumps({"schemaVersion": "1.0", "categories": []}))
        cases = {"one": {"b > a": "pass", "a > a": "known-difference", "mq > a": "unsupported"}, "two": {"b > a": "pass", "a > a": "pass", "mq > a": "not-tested"}}
        (root / "docs/functionality/results.json").write_text(json.dumps({"schemaVersion": "1.0", "adapters": {"a": "1.0", "b": "1.0"}, "cases": cases}))
        (root / "docs/functionality/mqtt.json").write_text(json.dumps({"schemaVersion": "1.0", "cases": {
            "one": {"mq > mq": "pass", "b > mq": "known-difference", "b > relay > mq": "dependency"}, "two": {"mq > mq": "pass", "b > mq": "pass", "b > relay > mq": "not-tested"}}}))
        (root / "tests/features.tsv").write_text("")
        (root / "tests/known-differences.tsv").write_text("# evidence\nb\ta\tone\ttimeout\tan-id\t" + evidence)
        (root / "own/x/mqtt-differences.tsv").write_text("b\ta\tone\ttimeout\tother-id\tdocs/COMPATIBILITY.md#the-results\n")
        (root / "versions.yaml").write_text('implementations:\n  a:\n    upstream: "A"\n    version: "v1.2-3-gabc"\n  b:\n    upstream: "B"\n    version: "2.0"\n'
                                            '  mq:\n    upstream: "M"\n    version: "3.0"\nown_implementations:\n  ours:\n    build: "own/x"\n    image: "example/ours"\n')
        (root / "Makefile").write_text("ADAPTERS ?= b a\nMQTT_ADAPTERS ?= mq b\n")
        (root / "README.md").write_text(readme)
        (root / "docs/COMPATIBILITY.md").write_text("# a b mq\n## The results!\n<!-- generated: versions -->\n<!-- /generated -->\n<!-- generated: results -->\nold\n<!-- /generated -->\n"
                                                    "<!-- generated: measurements -->\n<!-- /generated -->\n"
                                                    "<!-- generated: mqtt-results -->\n<!-- /generated -->\n")
        for path, text in (("AGENTS.md", "a, b and mq"), ("docs/CAPABILITIES.md", "| a | b | mq |"), ("THIRD_PARTY_NOTICES.md", "ads-interop-a ads-interop-b ads-interop-mq"),
                           (".github/workflows/upstream.yml", "adapter: [a, b, mq]")):
            (root / path).write_text(text)
        return root

    README = "| `a` | A, 3 commits after v1.2 |\n| `b` | 2.0 |\n| `mq` | 3.0 |\n<!-- generated: results -->\n<!-- /generated -->\n<!-- generated: measurements -->\n<!-- /generated -->\n"

    def test_generated_parts(self):
        m = functionality.Matrix(self.root(self.README))
        pages, bad = m.documents()
        self.assertEqual(bad, [])
        self.assertIn("`make matrix` has 2 cases for each of the 3 pairs", pages["README.md"])
        # In the order of the Makefile, passes and known differences.
        self.assertIn("| Client | a |\n|---|---|\n| b | 2, 0 |\n| a | 1, 1 = |\n| mq | 0, 0 |\n\n`=` marks a pair with the same protocol engine on both sides", pages["README.md"])
        # Three pairs ran; a > a is one engine with itself; b and mq are two engines against a.
        self.assertIn("| 3 pairs of 3 client adapters and 1 server adapters, 2 cases each |", pages["README.md"])
        self.assertIn("| 3 client engines, 1 server engines |", pages["README.md"])
        self.assertIn("| 2 pairs of engines, in 2 of the adapter pairs; 1 adapter pairs have the same engine on both sides |", pages["README.md"])
        self.assertIn("The same engine on both sides: a > a.", pages["README.md"])
        page = pages["docs/COMPATIBILITY.md"]
        self.assertNotIn("old", page)
        self.assertIn("| a | A | v1.2-3-gabc |\n| b | B | 2.0 |", page)
        self.assertIn("| mq | mq | Direct, same engine | 2 | 0 | 0 | 0 |\n| b | mq | Direct | 1 | 1 | 0 | 0 |\n| b | mq | Through a relay | 0 | 0 | 0 | 2 |", page)
        self.assertIn("adapter pairs 2; client engines 2, server engines 1; pairs of different engines 1.", page)
        derived = json.loads(m.render()["docs/functionality/engines.json"])
        self.assertEqual(derived["matrix"]["pairs"]["a > a"], {"clientEngine": "A", "serverEngine": "A", "sameEngine": True})
        self.assertEqual(derived["matrix"]["pairs"]["b > a"]["sameEngine"], False)
        self.assertEqual((derived["matrix"]["adapterPairs"], derived["matrix"]["differentEngineAdapterPairs"], derived["matrix"]["enginePairs"]), (3, 2, 2))
        self.assertEqual(derived["mqtt"]["direct"]["pairs"]["mq > mq"]["sameEngine"], True)
        self.assertEqual(list(derived["mqtt"]["relayed"]["pairs"]), ["b > relay > mq"])
        self.assertEqual(list(m.stale()), [])
        # A page that is rendered twice does not change.
        (m.root / "README.md").write_text(pages["README.md"])
        self.assertEqual(m.documents()[0]["README.md"], pages["README.md"])
        self.assertIn("the adapter `ours` (`example/ours`), built from [own/x](../own/x/README.md)", m.render()["docs/FUNCTIONALITY.md"])

    def test_a_part_that_is_missing_or_unknown(self):
        m = functionality.Matrix(self.root(self.README.replace("results", "numbers")))
        self.assertEqual(m.documents()[1], ["README.md: no generated part results", "README.md: numbers is no generated part of it"])


    def test_stale(self):
        for readme, want in ((self.README.replace("| `b` | 2.0 |", "| `b` | 1.9 |"), "README.md: the table of adapters has no row for b with its version 2.0"),
                             (self.README.replace("3 commits after v1.2", "v1.2"), "no row for a with its version v1.2-3-gabc"),
                             (self.README.replace("| `mq` | 3.0 |\n", ""), "no row for mq")):
            self.assertTrue(any(want in p for p in functionality.Matrix(self.root(readme)).stale()), want)
        root = self.root(self.README)
        (root / "AGENTS.md").write_text("a, b-two and mq")
        (root / "THIRD_PARTY_NOTICES.md").write_text("ads-interop-a ads-interop-b mq")
        (root / "Makefile").write_text("ADAPTERS ?= b a\nMQTT_ADAPTERS ?= b\n")
        self.assertEqual(list(functionality.Matrix(root).stale()), ["the Makefile has the adapters ['a', 'b'], and versions.yaml ['a', 'b', 'mq']",
                                                                    "AGENTS.md does not name the adapter b"])
        (root / "Makefile").write_text("ADAPTERS ?= b a\nMQTT_ADAPTERS ?= mq\n")
        self.assertIn("THIRD_PARTY_NOTICES.md does not name the adapter mq", list(functionality.Matrix(root).stale()))

    def test_evidence_of_known_differences(self):
        self.assertEqual(list(functionality.evidence_problems(self.root(self.README))), [])
        for evidence in ("docs/COMPATIBILITY.md#gone", "docs/NOTHING.md#the-results", "README.md", "http://example.com/x", "../README.md#x", "seen once"):
            bad = list(functionality.evidence_problems(self.root(self.README, evidence + "\n")))
            self.assertEqual(bad, ["tests/known-differences.tsv: the evidence %s of an-id is no https URL and no section of a document under docs/" % evidence])

    def test_this_repository(self):
        m = functionality.Matrix()
        pages, bad = m.documents()
        self.assertEqual(bad + list(m.stale()) + list(functionality.evidence_problems()), [])
        for path, page in pages.items():
            self.assertEqual((functionality.ROOT / path).read_text(encoding="utf-8"), page, path)


class Engines(unittest.TestCase):
    """What counts as independent verification: pairs of different protocol engines, each pair of engines once."""

    VERSIONS = ('implementations:\n  lib:\n    upstream: "Lib"\n  binding:\n    upstream: "Binding"\n    engine_client: "Lib"\n    engine_server: "Binding"\n'
                '  v7:\n    upstream: "Net 7"\n    engine: "Net"\n  v8:\n    upstream: "Net 8"\n    engine: "Net"\n  other:\n    upstream: "Other"\n')
    NAMES = ("lib", "binding", "v7", "v8", "other")

    def engines(self, cases):
        m = Case.matrix(self, [implementation(n) for n in self.NAMES], cases, adapters=self.NAMES)
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / "versions.yaml").write_text(self.VERSIONS)
            m.engines = functionality.engines(pathlib.Path(tmp))
        return m

    def test_the_same_engine_on_both_sides(self):
        m = self.engines({"one.a": {"other > other": "pass", "v7 > v8": "pass", "v8 > v8": "pass"}, "one.b": {}, "two": {}})
        # One adapter with itself, and two versions of one family: every result is there, and none is independent.
        self.assertFalse(any(m.independent(c, s) for c, s in (("other", "other"), ("v7", "v8"), ("v8", "v7"), ("v8", "v8"))))
        self.assertEqual(m.pairs("a.one"), ([], [], []))
        self.assertEqual(m.same_stack("a.one"), [("other", "other"), ("v7", "v8"), ("v8", "v8")])
        self.assertIsNone(m.level("v8", "a.one", "server"))
        self.assertEqual(m.evidence("v8", "a.one", "server"), "S X O")
        self.assertIn("| one | 2 | none | none | none | other: other<br>v8: v7 = v8 | none | no |", m.render()["docs/FUNCTIONALITY.md"])

    def test_two_adapters_with_one_engine(self):
        m = self.engines({"one.a": {"lib > other": "pass", "binding > other": "pass", "v7 > other": "pass", "v8 > other": "pass"}, "one.b": {}, "two": {}})
        good = m.pairs("a.one")[0]
        # Four adapter pairs ran and are shown; they are two pairs of engines.
        self.assertEqual(len(good), 4)
        self.assertEqual(m.engine_pairs(good), [("Lib", "Other"), ("Net", "Other")])
        self.assertIn("| one | 2 | other: binding = lib, v7 = v8 | 2 | none |", m.render()["docs/FUNCTIONALITY.md"])
        self.assertEqual(m.level("other", "a.one", "server"), "behaviour")

    def test_different_engines(self):
        m = self.engines({"one.a": {"lib > other": "pass", "other > v8": "pass"}, "one.b": {"lib > other": "pass", "other > v8": "pass"}, "two": {}})
        self.assertTrue(m.independent("lib", "other") and m.independent("other", "v8"))
        self.assertEqual(m.engine_pairs(m.pairs("a.one")[0]), [("Lib", "Other"), ("Other", "Net")])
        self.assertEqual(m.level("lib", "a.one", "client"), "behaviour")

    def test_an_engine_for_each_role(self):
        # A binding has the engine of its library as client, and its server is an engine of its own.
        m = self.engines({"one.a": {"binding > binding": "pass", "lib > binding": "pass", "binding > lib": "pass", "lib > lib": "pass"}, "one.b": {}, "two": {}})
        self.assertTrue(m.independent("binding", "binding"))
        self.assertTrue(m.independent("lib", "binding"))
        self.assertFalse(m.independent("binding", "lib"))  # the engine of the library on both sides, under two names
        self.assertEqual(m.pairs("a.one")[0], [("binding", "binding"), ("lib", "binding")])
        self.assertEqual(m.engine_pairs(m.pairs("a.one")[0]), [("Lib", "Binding")])
        self.assertEqual(m.same_stack("a.one"), [("binding", "lib"), ("lib", "lib")])

    def test_three_measurements(self):
        pairs = [(c, s) for c in self.NAMES for s in ("binding", "v8", "other")]
        m = self.engines({"one.a": {"%s > %s" % p: "pass" for p in pairs}, "one.b": {}, "two": {}})
        got = m.measurements(pairs)
        self.assertEqual((got["adapterPairs"], got["clientAdapters"], got["serverAdapters"]), (15, 5, 3))
        self.assertEqual((got["clientEngines"], got["serverEngines"]), (["Lib", "Net", "Other"], ["Binding", "Net", "Other"]))
        # v7 > v8, v8 > v8 and other > other are one engine with itself; of the 12 others, 3 client engines with 3 server engines less 2.
        self.assertEqual(got["sameEnginePairs"], [("other", "other"), ("v7", "v8"), ("v8", "v8")])
        self.assertEqual((got["differentEngineAdapterPairs"], got["enginePairs"]), (12, 7))

    def test_this_repository(self):
        m = functionality.Matrix()
        self.assertFalse(m.independent("pyads", "adslib"))
        self.assertTrue(m.independent("pyads", "pyads"))
        self.assertFalse(m.independent("beckhoff-dotnet-mqtt", "beckhoff-dotnet"))
        self.assertFalse(m.independent("adslib", "adslib"))
        self.assertEqual(m.engine_pairs([("adslib", "ads-rs"), ("pyads", "ads-rs")]), [("Beckhoff AdsLib", "ads (ads-rs)")])


if __name__ == "__main__":
    unittest.main()
