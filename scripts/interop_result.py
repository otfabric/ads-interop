#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Writes and judges interop-result-v1 documents (results.json).

The schema is schemas/interop-result-v1.schema.json, copied from
otfabric/engineering. Only the outcome "pass" counts as passing. A run fails
on a fail or infra-error (when a gate is set, only one that involves the gate),
on a waiver that no longer reproduces, and on fewer passes than the floor: an
all-skipped run is never green.

    interop_result.py <results.json> [--floor N]

checks a document against the schema (when the jsonschema package is
installed) and the rules above; the exit status is 1 when the run failed.
"""

import datetime
import json
import os
import platform
import re
import subprocess
import sys

REPOSITORY = "otfabric/ads-interop"
OUTCOMES = ("pass", "fail", "unsupported", "not-tested", "known-difference", "infra-error")
SCHEMA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schemas", "interop-result-v1.schema.json")


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def version_field(root, key):
    """A top-level "key: value" of versions.yaml, or None."""
    with open(os.path.join(root, "versions.yaml")) as f:
        m = re.search(r'^%s: "([^"]+)"' % re.escape(key), f.read(), re.M)
    return m.group(1) if m else None


def git_sha(root):
    p = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else "0000000"


def host():
    h = {"os": platform.system().lower(), "arch": platform.machine(), "kernel": platform.release()}
    if os.environ.get("RUNNER_NAME"):
        h["runner"] = os.environ["RUNNER_NAME"]
    return h


def repo_digest(image, docker=("docker",)):
    """The image@sha256 reference of a pulled image; None for a local build,
    which has no registry digest."""
    p = subprocess.run(list(docker) + ["image", "inspect", "--format", "{{json .RepoDigests}}", image],
                       capture_output=True, text=True)
    if p.returncode != 0:
        return None
    digests = json.loads(p.stdout or "[]")
    return digests[0] if digests else None


def evidence(root, text, sha=None):
    """The evidence of a waiver as a URL. A line of a table that points at a document of this repository, because the
    difference is an observation of this harness and no upstream page has it, gets the URL of that document at the
    commit of the run."""
    if re.match(r"https?://", text):
        return text
    return "https://github.com/%s/blob/%s/%s" % (REPOSITORY, sha or git_sha(root), text)


CLASSES = {"independent": "independent verification, another engine on the other side", "internal": "internal, the same engine on every side"}


def classify(results, engines):
    """Says of each result with the engine of our own stack on a side what kind of evidence it is. It is derived from
    the pair and from the engine that each side declares, never from the name of an adapter: "internal" when the same
    engine is on every side (our stack with itself, or with anything that wraps its engine), "independent" when another
    engine is on the other side. A result without an engine of ours gets nothing: it is one of the references among
    each other.

    engines is {adapter: {"client": engine, "server": engine, "own": bool}}, as functionality.engines gives it: an
    adapter can have another engine as client than as server, and a role that is neither (one adapter alone) has
    both. An adapter that is not in it has an engine of its own, with its name. What stands between the two
    ("through") is no side, and "<adapter>, registered" is that adapter."""
    ours = {e[role] for e in engines.values() if e["own"] for role in ("client", "server")}
    for r in results:
        found = set()
        for role, text in r["roles"].items():
            name = text.partition(",")[0]
            entry = engines.get(name, {"client": name, "server": name})
            found |= {entry[role]} if role in ("client", "server") else set() if role == "through" else {entry["client"], entry["server"]}
        r.pop("evidenceClass", None)
        if found & ours:
            r["evidenceClass"] = "internal" if found <= ours else "independent"
    return results


def by_class(results):
    """{class: summary} of the results that classify marked, in the order of CLASSES."""
    return {c: summarize([r for r in results if r.get("evidenceClass") == c]) for c in CLASSES if any(r.get("evidenceClass") == c for r in results)}


def summarize(results):
    summary = {o: 0 for o in OUTCOMES}
    for r in results:
        summary[r["outcome"]] += 1
    return summary


# The categories of every published report. What an implementation does not have and what no run tried are two gaps, and
# an infra-error, a test without a result, is no difference that was seen: none is added to another.
CATEGORIES = {"Passed": "pass", "Documented difference": "known-difference", "Unsupported": "unsupported", "Not tested": "not-tested",
              "Failed": "fail", "Infrastructure error": "infra-error"}


def categories(summary):
    """{category: number} of a summary, every category also when it is 0."""
    return {name: summary[outcome] for name, outcome in CATEGORIES.items()}


def category_table(summaries):
    """The lines of a table with the categories of each named summary and of all together, and what was exercised:
    the cases that ran on both sides, so a case that a side does not have is neither a pass nor hidden."""
    rows = [(name, categories(s)) for name, s in summaries.items()]
    total = {c: sum(row[c] for _, row in rows) for c in CATEGORIES}
    cases = sum(total.values())
    line = lambda name, row: "| %s | %d | %s |" % (name, sum(row.values()), " | ".join(str(row[c]) for c in CATEGORIES))  # noqa: E731
    share = lambda n, of: "%.2f %%" % (100 * n / of) if of else "-"  # noqa: E731
    lines = ["| | Cases | %s |" % " | ".join(CATEGORIES), "|---|" + "---:|" * (1 + len(CATEGORIES))] + [line(*row) for row in rows]
    if len(rows) > 1:
        lines.append(line("**Total**", total))
    lines.append("| Share | %s | %s |" % (share(cases, cases), " | ".join(share(total[c], cases) for c in CATEGORIES)))
    ran = cases - total["Unsupported"] - total["Not tested"]
    return lines + ["", "%d cases were exercised, and %s of them passed without a documented difference." % (ran, share(total["Passed"], ran))]


def problems(doc, floor=1):
    """Why the run failed; an empty list when it passed."""
    gate = doc.get("gate")
    out = []
    for r in doc["results"]:
        if r["outcome"] in ("fail", "infra-error") and (not gate or gate in r["roles"].values()):
            out.append("%s %s (%s): %s" % (r["outcome"], r["id"], ", ".join(r["roles"].values()), r.get("reason", "")[:200]))
    for w in doc.get("waivers", []):
        if not w["reproduced"]:
            out.append("stale waiver %s: it no longer reproduces; remove it" % w["id"])
    passes = sum(1 for r in doc["results"] if r["outcome"] == "pass")
    if passes < floor:
        out.append("%d passing results, the floor is %d: this run proves nothing" % (passes, floor))
    return out


def write(path, doc):
    """Fills in the summary and writes the document."""
    doc["summary"] = summarize(doc["results"])
    with open(path, "w") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
        f.write("\n")


def schema_errors(doc):
    """Schema violations; empty without the jsonschema package."""
    try:
        import jsonschema
    except ImportError:
        return []
    with open(SCHEMA) as f:
        schema = json.load(f)
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    return ["%s: %s" % ("/".join(str(p) for p in e.absolute_path), e.message) for e in validator.iter_errors(doc)]


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    floor = int(argv[argv.index("--floor") + 1]) if "--floor" in argv else 1
    with open(argv[0]) as f:
        doc = json.load(f)
    bad = ["schema: " + e for e in schema_errors(doc)] + problems(doc, floor)
    print("%s: %s" % (argv[0], ", ".join("%d %s" % (doc["summary"][o], o) for o in OUTCOMES)))
    for p in bad:
        print("FAIL " + p, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
