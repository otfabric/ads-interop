#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of scripts/release-results.py, which refuses a release whose results are missing, incomplete or not a pass."""

import contextlib
import copy
import importlib.util
import io
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import interop_result
import selftest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("release_results", HERE / "release-results.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
COMMIT = "0123456789abcdef0123456789abcdef01234567"

try:
    import jsonschema  # noqa: F401
    HAVE_SCHEMA = True
except ImportError:
    HAVE_SCHEMA = False


COUNTS = "the expected answer in 3 of 5 attempts, first-sample-before-the-handle in 2, first-sample-twice in 0"


def row(suite, rid, client, server, outcome="pass"):
    dependency = outcome == "dependency"
    r = {"id": "%s.%s" % (suite, rid), "suite": suite, "feature": rid.split(".")[0], "roles": {"client": client, "server": server},
         "outcome": "not-tested" if dependency else outcome, "durationMs": 1}
    if outcome != "pass":
        r["reason"] = "dependency: x" if dependency else "x"
    if outcome == "known-difference":
        r["waiver"] = "w"
    return r


def rows(suite):
    recorded = release.recorded()
    if suite == "smoke":
        return [{**row(suite, "case.%d" % i, a, a), "roles": {"server": a}} for a in release.adapters("smoke") for i in range(15)]
    if suite == "matrix":
        return [row(suite, case, *pair.split(" > "), outcome) for case, v in recorded.items() for pair, outcome in v.items()]
    if suite == "mqtt":
        out = []
        for case, v in selftest.mqtt_recorded().items():
            for pair, outcome in v.items():
                client, *through, server = pair.split(" > ")
                out.append(row(suite, case, client, server, outcome))
                out[-1]["roles"].update({"through": t for t in through})
                if not through and selftest.is_race(selftest.table("mqtt-differences.tsv", 6), client, server, case):
                    out[-1]["reason"] = COUNTS
        return out
    differences = {tuple(d[:3]) for d in selftest.table("secure-differences.tsv", 5)}
    out = []
    for c, s in selftest.SECURE_PAIRS["shared-ca"]:
        out += [row(suite, case[0], c, s, recorded[case[0]]["%s > %s" % (c, s)]) for case in selftest.table("cases.tsv", 4)]
        out += [row(suite, rid, c, s, "known-difference" if (c, s, rid) in differences else "pass") for rid in selftest.SHARED_CA]
    return out + [row(suite, rid, c, s) for c, s in selftest.SECURE_PAIRS["fingerprint"] for rid in selftest.FINGERPRINT]


@unittest.skipUnless(HAVE_SCHEMA, "no jsonschema package")
class ReleaseResults(unittest.TestCase):
    ROWS = {suite: rows(suite) for suite in release.SUITES}

    @classmethod
    def setUpClass(cls):
        cls.whole = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.whole)
        for arch, machine in (("amd64", "x86_64"), ("arm64", "aarch64")):
            for suite in release.SUITES:
                path = cls.whole / ("results-" + arch) / suite / "results.json"
                path.parent.mkdir(parents=True)
                interop_result.write(path, {
                    "schemaVersion": "1.0", "repository": "otfabric/ads-interop", "interopVersion": interop_result.version_field(release.ROOT, "interop_version"),
                    "contractVersion": "1.0", "gitSha": COMMIT, "startedAt": interop_result.now(), "finishedAt": interop_result.now(),
                    "host": {"os": "linux", "arch": machine}, "reproduce": "x", "waivers": [],
                    "implementations": [{"name": a, "upstream": a, "version": "1.0.0", "license": "MIT", "independent": True} for a in release.adapters(suite)],
                    "results": cls.ROWS[suite]})

    def setUp(self):
        # Results that a test did not change are held against the schema in test_schema only.
        check, same = interop_result.schema_errors, list(self.ROWS.values())
        patch = mock.patch.object(interop_result, "schema_errors", lambda doc: check({**doc, "results": doc["results"][:1]} if doc["results"] in same else doc))
        patch.start()
        self.addCleanup(patch.stop)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        shutil.copytree(self.whole, self.tmp, dirs_exist_ok=True)

    def path(self, suite, arch):
        return self.tmp / ("results-" + arch) / suite / "results.json"

    def change(self, suite, arch, f):
        doc = json.loads(self.path(suite, arch).read_text())
        f(doc)
        interop_result.write(self.path(suite, arch), doc)

    def run_it(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = release.main([str(a) for a in args])
        return code, err.getvalue()

    def refused(self, why, suite, arch="arm64"):
        """Neither pushes the images of that architecture, nor makes a release."""
        code, err = self.run_it("check", COMMIT, arch, self.tmp / ("results-" + arch))
        self.assertEqual(code, 1, why)
        self.assertRegex(err, why)
        code, err = self.run_it("collect", COMMIT, self.tmp, self.tmp / "out")
        self.assertEqual(code, 1, why)
        self.assertRegex(err, "FAIL %s, %s: .*%s" % (suite, arch, why))
        self.assertFalse((self.tmp / "out").exists())

    def test_schema(self):
        mock.patch.stopall()
        for suite in release.SUITES:
            self.assertEqual(interop_result.schema_errors(json.loads(self.path(suite, "amd64").read_text())), [])
        self.change("secure", "arm64", lambda d: [r.pop("durationMs") for r in d["results"]])
        self.refused("schema: .*durationMs", "secure")
        self.assertIn("more", self.run_it("collect", COMMIT, self.tmp, self.tmp / "out")[1])

    def test_complete(self):
        for arch in release.MACHINES:
            self.assertEqual(self.run_it("check", COMMIT, arch, self.tmp / ("results-" + arch)), (0, ""))
        self.assertEqual(self.run_it("collect", COMMIT, self.tmp, self.tmp / "out"), (0, ""))
        self.assertEqual(sorted(p.name for p in (self.tmp / "out").iterdir()),
                         ["matrix-amd64.json", "matrix-arm64.json", "mqtt-amd64.json", "mqtt-arm64.json", "results.md", "secure-amd64.json", "secure-arm64.json", "smoke-amd64.json", "smoke-arm64.json"])
        for suite in release.SUITES:
            for arch in release.MACHINES:
                self.assertEqual((self.tmp / "out" / ("%s-%s.json" % (suite, arch))).read_bytes(), self.path(suite, arch).read_bytes())
        text = (self.tmp / "out" / "results.md").read_text()
        for arch in release.MACHINES:
            self.assertRegex(text, r"### Outcomes, %s\n\n\| \| Cases \| Passed \| Documented difference \| Unsupported \| Not tested \| Failed \| Infrastructure error \|\n(.*\n)+?\| \*\*Total\*\* \| (\d+ \| ){5}0 \| 0 \|\n" % arch)
        self.assertRegex(text, r"\| aioads \| beckhoff-dotnet-mqtt \| different engines \| direct \| 3 pass, .*\n\| aioads \| beckhoff-dotnet-mqtt \| different engines \| relay \| 135 pass, ")
        # One engine on both sides is said so: it is no independent verification.
        self.assertIn("| beckhoff-dotnet-mqtt | beckhoff-dotnet-mqtt | same engine | direct |", text)
        self.assertIn("| adslib | adslib | same engine | fingerprint", text)
        self.assertIn("| beckhoff-dotnet | adslib | different engines | fingerprint", text)
        self.assertIn("| beckhoff-dotnet | beckhoff-dotnet | same engine | common CA |", text)
        self.assertIn("| adslib | beckhoff-dotnet | different engines | common CA |", text)
        self.assertIn("| secure.client-of-another-ca | adslib > beckhoff-dotnet | pass | pass |", text)
        self.assertIn("| secure.name-of-the-server | adslib > beckhoff-dotnet | known-difference | known-difference |", text)
        self.assertIn("| subscribe.on-change | beckhoff-dotnet-mqtt > beckhoff-dotnet-mqtt | %s | %s |" % (COUNTS, COUNTS), text)
        self.assertIn("No TwinCAT runtime or router was tested.", text)

    def test_missing(self):
        for suite in release.SUITES:
            with self.subTest(suite):
                text = self.path(suite, "arm64").read_text()
                self.path(suite, "arm64").unlink()
                self.refused("no results", suite)
                self.path(suite, "arm64").write_text(text[:-20])
                self.refused("no results", suite)
                self.path(suite, "arm64").write_text(text)
        shutil.rmtree(self.tmp / "results-amd64")
        self.refused("no results", "secure", "amd64")

    def test_failed(self):
        for suite in release.SUITES:
            for outcome in ("fail", "infra-error"):
                with self.subTest(suite=suite, outcome=outcome):
                    text = self.path(suite, "amd64").read_text()
                    self.change(suite, "amd64", lambda d: next(r for r in d["results"] if r["outcome"] == "pass").update(outcome=outcome, reason="broken"))
                    self.refused("broken", suite, "amd64")
                    self.path(suite, "amd64").write_text(text)

    def test_secure_test_that_did_not_run(self):
        for i in (0, -1):
            with self.subTest(i):
                self.change("secure", "arm64", lambda d: d["results"].pop(i))
                self.refused("no result", "secure")
                self.change("secure", "arm64", lambda d: d.update(results=self.ROWS["secure"]))

    def test_secure_test_that_was_skipped(self):
        for outcome in ("unsupported", "not-tested", "known-difference"):
            for rid in ("secure.client-of-another-ca", "fingerprint.another"):
                with self.subTest(outcome=outcome, rid=rid):
                    self.change("secure", "arm64", lambda d: next(r for r in d["results"] if r["id"] == "secure." + rid).update(outcome=outcome, reason="x", waiver="w"))
                    self.refused("%s.*%s" % (rid, outcome), "secure")
                    self.change("secure", "arm64", lambda d: d.update(results=self.ROWS["secure"]))

    def test_mqtt_case_that_changed(self):
        for change in (lambda rows: rows.pop(), lambda rows: rows.append(rows[0]),
                       lambda rows: next(r for r in rows if r["outcome"] == "pass").update(outcome="unsupported", reason="x")):
            self.change("mqtt", "arm64", lambda d: change(d["results"]))
            self.refused("no result|2 results|is recorded", "mqtt")
            self.change("mqtt", "arm64", lambda d: d.update(results=self.ROWS["mqtt"]))

    def test_a_race_has_two_right_outcomes(self):
        """Seen or not, a run is good, and it has to say how often. Another outcome is a failure."""
        never = "the expected answer in 5 of 5 attempts, first-sample-before-the-handle in 0, first-sample-twice in 0"
        for outcome, reason, want in [("pass", never, None), ("known-difference", COUNTS, None), ("known-difference", "timeout", "how often"),
                                      ("unsupported", "x", "is recorded"), ("fail", "attempt 2: x", "attempt 2")]:
            with self.subTest(outcome=outcome, reason=reason):
                def one(d, outcome=outcome, reason=reason):
                    r = next(r for r in d["results"] if r["id"] == "mqtt.subscribe.on-change" and r["roles"]["client"] == "beckhoff-dotnet-mqtt")
                    r.update(outcome=outcome, reason=reason)
                    if outcome != "known-difference":
                        del r["waiver"]
                self.change("mqtt", "arm64", one)
                if want:
                    self.refused(want, "mqtt")
                else:
                    self.assertEqual(self.run_it("check", COMMIT, "arm64", self.tmp / "results-arm64"), (0, ""))
                self.change("mqtt", "arm64", lambda d: d.update(results=copy.deepcopy(self.ROWS["mqtt"])))

    def test_a_relayed_result_is_no_direct_one(self):
        """Neither can stand for the other, and the summary counts them apart."""
        direct, relayed = [[r for r in self.ROWS["mqtt"] if r["roles"]["client"] == "aioads" and ("through" in r["roles"]) == t] for t in (False, True)]
        self.assertEqual({r["id"] for r in direct}, {"mqtt." + c for c in selftest.MQTT_CASES})
        self.assertEqual(next(r["outcome"] for r in direct if r["id"] == "mqtt.mqtt.direct"), "known-difference")
        self.assertGreater(sum(r["outcome"] == "pass" for r in relayed), 100)
        for change in (lambda r: r["roles"].pop("through"), lambda r: r["roles"].update(through="another")):
            def one(d, change=change):
                change(next(r for r in d["results"] if "through" in r["roles"]))
            self.change("mqtt", "arm64", one)
            self.refused("no result|no such", "mqtt")
            self.change("mqtt", "arm64", lambda d: d.update(results=copy.deepcopy(self.ROWS["mqtt"])))

    def test_other_run(self):
        self.change("secure", "arm64", lambda d: d.update(gitSha="f" * 40))
        self.refused("commit is", "secure")
        self.change("secure", "arm64", lambda d: d.update(gitSha=COMMIT, interopVersion="0.0.1"))
        self.refused("version is", "secure")
        shutil.copy(self.path("secure", "amd64"), self.path("secure", "arm64"))
        self.refused("architecture is x86_64", "secure")
        shutil.copy(self.path("smoke", "arm64"), self.path("secure", "arm64"))
        self.refused("not of this suite", "secure")

    def test_adapter_lost(self):
        lost = release.adapters("smoke")[-1]
        self.change("smoke", "arm64", lambda d: d.update(results=[r for r in d["results"] if r["roles"] != {"server": lost}]))
        self.refused("%s: 0 passing" % lost, "smoke")
        self.change("secure", "amd64", lambda d: d["implementations"].pop())
        self.refused("adapters is", "secure", "amd64")

    def test_the_workflow_attaches_every_suite(self):
        text = (release.ROOT / ".github" / "workflows" / "release.yml").read_text()
        lists = re.findall(r"\{([a-z,]+)\}-\{amd64,arm64\}\.json", text)
        self.assertEqual([set(x.split(",")) for x in lists], [set(release.SUITES)] * 2)

    def test_a_release_names_every_image_by_digest(self):
        """A local build has no digest: the workflow adds those of the pushed images, and collect wants them."""
        code, err = self.run_it("collect", COMMIT, self.tmp, self.tmp / "out", "--images")
        self.assertEqual(code, 1)
        self.assertRegex(err, "FAIL smoke, amd64: adslib has the image none")
        self.assertFalse((self.tmp / "out").exists())
        digests = self.tmp / "digests.txt"
        digests.write_text("".join("%s sha256:%064x\n" % (a, n) for n, a in enumerate(release.adapters("smoke"))))
        for arch in release.MACHINES:
            self.assertEqual(self.run_it("images", digests, self.tmp / ("results-" + arch)), (0, ""))
        doc = json.loads(self.path("mqtt", "arm64").read_text())
        self.assertEqual({i["name"]: i["image"] for i in doc["implementations"]},
                         {a: "%s/ads-interop-%s@sha256:%064x" % (selftest.REGISTRY, a, release.adapters("smoke").index(a)) for a in release.adapters("mqtt")})
        self.assertEqual(interop_result.schema_errors(doc), [])
        self.assertEqual(self.run_it("collect", COMMIT, self.tmp, self.tmp / "out", "--images"), (0, ""))
        # The image of another adapter is not that of this one.
        self.change("matrix", "amd64", lambda d: d["implementations"][0].update(image=d["implementations"][1]["image"]))
        code, err = self.run_it("collect", COMMIT, self.tmp, self.tmp / "out2", "--images")
        self.assertEqual(code, 1)
        self.assertRegex(err, "not one of its own by digest")

    def test_images_writes_nothing_when_a_digest_is_missing(self):
        digests = self.tmp / "digests.txt"
        before = self.path("smoke", "amd64").read_bytes()
        for text, why in (("adslib sha256:%064x\n" % 1, "no digest for"), ("adslib latest\n", "no line with an adapter and a digest")):
            digests.write_text(text)
            code, err = self.run_it("images", digests, self.tmp / "results-amd64")
            self.assertEqual(code, 1)
            self.assertIn(why, err)
            self.assertEqual(self.path("smoke", "amd64").read_bytes(), before)
        (self.tmp / "results-amd64" / "mqtt" / "results.json").unlink()
        digests.write_text("".join("%s sha256:%064x\n" % (a, 1) for a in release.adapters("smoke")))
        self.assertIn("mqtt: no results", self.run_it("images", digests, self.tmp / "results-amd64")[1])
        self.assertEqual(self.path("smoke", "amd64").read_bytes(), before)

    def test_the_workflow_adds_the_digests_after_the_push(self):
        text = (release.ROOT / ".github" / "workflows" / "release.yml").read_text()
        order = [text.index(step) for step in ("release-results.py check", "make publish-arch", "release-results.py images", "upload-artifact", "collect \"$GITHUB_SHA\" results . --images")]
        self.assertEqual(order, sorted(order))

    def test_usage(self):
        for args in ((), ("check", COMMIT, "riscv", "x"), ("collect", COMMIT, "x"), ("x", "x", "x", "x"), ("images", "x"), ("check", COMMIT, "amd64", "x", "--images")):
            self.assertEqual(self.run_it(*args)[0], 2)


if __name__ == "__main__":
    unittest.main()
