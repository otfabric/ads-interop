#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The test results of a release: complete and passed, or there is no release.

    scripts/release-results.py check   <commit> <arch> <reports>
    scripts/release-results.py images  <digests> <reports>
    scripts/release-results.py collect <commit> <results> <out> [--images]

check judges <reports>/<suite>/results.json of one architecture (amd64, arm64),
before its images are pushed. collect judges those of both, in
<results>/results-<arch>/<suite>/results.json, and writes the assets of the
GitHub release: <out>/<suite>-<arch>.json, unchanged, and <out>/results.md for
people. It writes nothing when anything is missing.

images runs between the two, after the images of an architecture were pushed:
only then does the registry have a digest for them. <digests> has a line
"<adapter> sha256:..." for each, as make digests prints them, and every
implementation of every <reports>/<suite>/results.json gets its image as
<registry>/ads-interop-<adapter>@<digest>. With --images, collect refuses a
document in which an implementation has none, or that of another adapter.

Each document has to be valid, of this commit, version and architecture, without
a fail, and complete: every adapter in smoke, the recorded outcome of every case
and pair in matrix, and every pair and case of Secure ADS in secure.
"""

import json
import re
import sys
from pathlib import Path

import functionality
import interop_result
import selftest

ROOT = Path(__file__).resolve().parent.parent
MACHINES = {"amd64": ("x86_64", "amd64"), "arm64": ("aarch64", "arm64")}
TRUST = {"shared-ca": "common CA", "fingerprint": "fingerprint, with the test target of AdsLib"}


def adapters(suite="matrix"):
    """The adapters that a suite has, as the Makefile says: those for ADS over MQTT have a suite of their own."""
    text = (ROOT / "Makefile").read_text()
    here, mqtt = (re.search(r"^%s \?= (.+)$" % name, text, re.M).group(1).split() for name in ("ADAPTERS", "MQTT_ADAPTERS"))
    return {"mqtt": mqtt, "smoke": list(dict.fromkeys(here + mqtt))}.get(suite, here)


def recorded():
    return json.loads((ROOT / "docs" / "functionality" / "results.json").read_text())["cases"]


def smoke_problems(doc):
    for adapter in adapters("smoke"):
        n = sum(1 for r in doc["results"] if adapter in r["roles"].values() and r["outcome"] == "pass")
        if n < 15:
            yield "%s: %d passing results, at least 15 are needed" % (adapter, n)


def matrix_problems(doc):
    old, new = recorded(), functionality.digest(doc)["cases"]
    for case in sorted(old.keys() | new.keys()):
        a, b = old.get(case, {}), new.get(case, {})
        for pair in sorted(a.keys() | b.keys()):
            if a.get(pair) != b.get(pair):
                yield "%s, %s: %s, and %s is recorded" % (case, pair, b.get(pair, "no result"), a.get(pair, "nothing"))


def secure_problems(doc):
    cases = [c[0] for c in selftest.table("cases.tsv", 4)]
    differences = selftest.table("secure-differences.tsv", 5)
    yield from selftest.secure_problems(doc["results"], None, cases, differences, recorded())
    # The cases of ADS have the outcome that they have without TLS. Those of TLS have to pass.
    known = {tuple(d[:3]) for d in differences}
    for r in doc["results"]:
        rid, pair = r["id"].partition(".")[2], (r["roles"]["client"], r["roles"]["server"])
        if rid not in cases and r["outcome"] != "pass" and (*pair, rid) not in known:
            yield "%s, %s > %s: %s, and it has to pass" % (rid, *pair, r["outcome"])


def image_problems(doc):
    """With a release, every implementation names the image that ran, by digest."""
    for i in doc["implementations"]:
        if not re.fullmatch(r"\S+/ads-interop-%s@sha256:[0-9a-f]{64}" % re.escape(i["name"]), i.get("image", "")):
            yield "%s has the image %s, not one of its own by digest" % (i["name"], i.get("image", "none"))


def add_images(digests, reports):
    """Writes the digests into the documents of reports, and returns what is wrong: then nothing is written."""
    found, bad, docs = {}, [], {}
    for line in Path(digests).read_text().splitlines():
        name, _, digest = line.partition(" ")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            bad.append("%s: %r is no line with an adapter and a digest" % (digests, line))
        found[name] = digest
    for suite in SUITES:
        path = Path(reports) / suite / "results.json"
        try:
            docs[path] = json.loads(path.read_text())
        except (OSError, ValueError) as e:
            bad.append("%s: no results: %s" % (suite, e))
            continue
        for i in docs[path]["implementations"]:
            if i["name"] not in found:
                bad.append("%s: no digest for %s" % (suite, i["name"]))
            else:
                i["image"] = "%s/ads-interop-%s@%s" % (selftest.REGISTRY, i["name"], found[i["name"]])
    for path, doc in () if bad else docs.items():
        interop_result.write(path, doc)
    return bad


SUITES = {"smoke": smoke_problems, "matrix": matrix_problems, "secure": secure_problems, "mqtt": lambda doc: selftest.mqtt_problems(doc["results"])}


def judge(path, suite, commit, arch, images=False):
    """The document, and why it is no evidence for this release."""
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        return None, ["%s, %s: no results: %s" % (suite, arch, e)]
    bad = ["schema: " + e for e in interop_result.schema_errors(doc)]
    if not bad:
        for what, got, want in (("commit", doc["gitSha"], (commit,)), ("architecture", doc["host"]["arch"], MACHINES[arch]),
                                ("version", doc["interopVersion"], (interop_result.version_field(ROOT, "interop_version"),)),
                                ("adapters", sorted(i["name"] for i in doc["implementations"]), (sorted(adapters(suite)),))):
            if got not in want:
                bad.append("%s is %s, not %s" % (what, got, want[0]))
        other = ["%s is not of this suite" % r["id"] for r in doc["results"] if r["suite"] != suite]
        bad += other or interop_result.problems(doc) + list(SUITES[suite](doc)) + (list(image_problems(doc)) if images else [])
    more = ["and %d more" % (len(bad) - 20)] if len(bad) > 20 else []
    return doc, ["%s, %s: %s" % (suite, arch, b) for b in bad[:20] + more]


def count(rows):
    summary = interop_result.summarize(rows)
    return ", ".join("%d %s" % (summary[o], o) for o in interop_result.OUTCOMES if summary[o])


def summary(docs):
    """results.md: docs is {(suite, arch): document}."""
    archs = list(MACHINES)
    lines = ["## Test results", "", "Each architecture was built and tested on a machine of its own. These are the images of this release.", "",
             "| Suite | %s |" % " | ".join(archs), "|---|" + "---|" * len(archs)]
    for suite in SUITES:
        lines.append("| %s | %s |" % (suite, " | ".join(count(docs[suite, a]["results"]) for a in archs)))
    for a in archs:
        lines += ["", "### Outcomes, %s" % a, ""] + interop_result.category_table({s: interop_result.summarize(docs[s, a]["results"]) for s in SUITES})
    declared = functionality.engines(ROOT)
    kind = lambda c, s: "same engine" if functionality.same_engine(declared, c, s) else "different engines"  # noqa: E731
    lines += ["", "Only a pass is a pass. *unsupported*: a side does not have it. *not-tested*: something before it was missing. "
              "*known-difference*: the implementations disagree, with evidence in `tests/`. *same engine*: one protocol engine is on both sides, "
              "so the pair shows that the engine agrees with itself and is no independent verification.", "", "### Secure ADS", "",
              "| Client | Server | Engines | Trust | %s |" % " | ".join(archs), "|---|---|---|---|" + "---|" * len(archs)]
    of = lambda arch, c, s: [r for r in docs["secure", arch]["results"] if r["roles"] == {"client": c, "server": s}]  # noqa: E731
    for mode, pairs in selftest.SECURE_PAIRS.items():
        for c, s in pairs:
            lines.append("| %s | %s | %s | %s | %s |" % (c, s, kind(c, s), TRUST[mode], " | ".join(count(of(a, c, s)) for a in archs)))
    lines += ["", "What has to be refused, or answered, and was looked at on both sides:", "",
              "| Case | Client > server | %s |" % " | ".join(archs), "|---|---|" + "---|" * len(archs)]
    for mode, cases in (("shared-ca", selftest.SHARED_CA), ("fingerprint", selftest.FINGERPRINT)):
        for rid in cases:
            for c, s in selftest.SECURE_PAIRS[mode]:
                lines.append("| %s | %s > %s | %s |" % (rid, c, s, " | ".join(
                    r["outcome"] for a in archs for r in of(a, c, s) if r["id"].partition(".")[2] == rid)))
    known = sorted({(w["id"], w["evidence"]) for a in archs for w in docs["secure", a].get("waivers", [])})
    if known:
        lines += ["", "Known differences with Secure ADS: %s." % ", ".join("[%s](%s)" % k for k in known)]
    lines += ["", "### ADS over MQTT", "",
              "*Direct*: the two talk to each other over the broker alone. *Relay*: a program of this repository stands between them, "
              "so it shows that each understands the messages of the other, and **not** that they work together.", "",
              "| Client | Server | Engines | Way | %s |" % " | ".join(archs), "|---|---|---|---|" + "---|" * len(archs)]
    for client, through, _ in selftest.mqtt_ways():
        way = {"client": client, "server": selftest.MQTT_SERVER, **({"through": through} if through else {})}
        lines.append("| %s | %s | %s | %s | %s |" % (client, selftest.MQTT_SERVER, kind(client, selftest.MQTT_SERVER), through or "direct",
                                                " | ".join(count([r for r in docs["mqtt", a]["results"] if r["roles"] == way]) for a in archs)))
    lines += ["", "Differences that are a race between two messages, which a run may see or not:", "", "| Case | Client > server | %s |" % " | ".join(archs),
              "|---|---|" + "---|" * len(archs)]
    known = selftest.table("mqtt-differences.tsv", 6)
    rows = lambda arch: {(r["id"].partition(".")[2], r["roles"]["client"], r["roles"]["server"]): r for r in docs["mqtt", arch]["results"]  # noqa: E731
                         if "through" not in r["roles"]}
    for case, c, s in sorted(k for k in rows(archs[0]) if selftest.is_race(known, k[1], k[2], k[0])):
        lines.append("| %s | %s > %s | %s |" % (case, c, s, " | ".join(rows(a)[case, c, s]["reason"] for a in archs)))
    lines += ["", "No TwinCAT runtime or router was tested. The other adapters have no Secure ADS.", ""]
    return "\n".join(lines)


def main(argv):
    images = argv[:1] == ["collect"] and argv[-1:] == ["--images"]
    argv = argv[:-1] if images else argv
    if argv[:1] == ["images"] and len(argv) == 3:
        bad = add_images(argv[1], argv[2])
        for line in bad:
            print("FAIL " + line, file=sys.stderr)
        return 1 if bad else 0
    if len(argv) != 4 or argv[0] not in ("check", "collect") or argv[0] == "check" and argv[2] not in MACHINES:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        import jsonschema  # noqa: F401
    except ImportError:
        raise SystemExit("the jsonschema package is needed: a release has no results that were not checked")
    if argv[0] == "check":
        places = {(s, argv[2]): Path(argv[3]) / s / "results.json" for s in SUITES}
    else:
        places = {(s, a): Path(argv[2]) / ("results-" + a) / s / "results.json" for s in SUITES for a in MACHINES}
    docs, bad = {}, []
    for (suite, arch), path in places.items():
        docs[suite, arch], problems = judge(path, suite, argv[1], arch, images)
        bad += problems
        if not problems:
            print("ok   %s, %s: %s" % (suite, arch, count(docs[suite, arch]["results"])))
    if argv[0] == "collect" and not bad:
        outcomes = {a: functionality.digest(docs["secure", a])["cases"] for a in MACHINES}
        if outcomes["amd64"] != outcomes["arm64"]:
            bad.append("secure: the architectures have different outcomes")
    for line in bad:
        print("FAIL " + line, file=sys.stderr)
    if bad:
        return 1
    if argv[0] == "collect":
        out = Path(argv[3])
        out.mkdir(parents=True, exist_ok=True)
        for (suite, arch), path in places.items():
            (out / ("%s-%s.json" % (suite, arch))).write_bytes(path.read_bytes())
        (out / "results.md").write_text(summary(docs))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
