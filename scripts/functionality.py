#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The functionality matrix: what ADS has, who supports it, and what was tested.

    functionality.py check             the data is valid and the pages are up to date
    functionality.py render            writes docs/FUNCTIONALITY.md and docs/functionality/*.md
    functionality.py record <results>  takes over the outcomes of a matrix run
    functionality.py compare <results> fails when a run has other outcomes than recorded

What an implementation supports is written down, in docs/functionality. What an
adapter offers and what was tested is not: it follows from the cases that
tests/features.tsv ties to a feature, and the recorded outcomes of a run.
"""

import collections
import hashlib
import json
import pathlib
import re
import sys

import interop_result
import transactions

try:
    import jsonschema
except ImportError:
    jsonschema = None  # the schemas are not checked then; CI has the package

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "functionality"
STATUS = {"supported": "yes", "partial": "part", "raw": "raw", "unsupported": "no", "unverified": "?", "not-applicable": "–"}
BASIS = ("documented", "header", "observed", "extension")
ROLES = ("client", "server")
RAN = ("pass", "known-difference")
# How far an independent implementation confirms a feature, the most first.
LEVELS = {"behaviour": "C", "partial": "P", "deviations": "K", "exchange": "R"}
VERIFICATION = (*LEVELS, "own", "none")
FEATURE_ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*\.[a-z0-9]+(-[a-z0-9]+)*")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_table(path, columns):
    rows = [line.split("\t") for line in path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    for row in rows:
        if len(row) != columns:
            raise ValueError("%s: %r has %d columns, not %d" % (path.name, row[0], len(row), columns))
    return rows


def every_case(root):
    """The IDs of all cases that a run of the matrix has for each pair."""
    names = ("cases.tsv", "method-cases.tsv", "type-cases.tsv", "file-cases.tsv")
    return [row[0] for name in names for row in read_table(root / "tests" / name, 4)] + [transactions.name(t) for t in transactions.SCENARIOS]


def incomplete(rows, cases, pairs):
    """What keeps results from having one outcome for each case and pair: missing, duplicate and unknown ones."""
    seen = collections.Counter((r["id"].partition(".")[2], r["roles"]["client"], r["roles"]["server"]) for r in rows)
    want = collections.Counter((case, c, s) for case in cases for c, s in pairs)
    yield from ("%s, %s > %s: %s" % (*k, problem) for k, problem in sorted(
        [(k, "there twice in the lists of cases") for k, n in want.items() if n > 1] + [(k, "no result") for k in want.keys() - seen.keys()]
        + [(k, "no such case or pair") for k in seen.keys() - want.keys()] + [(k, "%d results" % n) for k, n in seen.items() if n > 1]))


def pins(section, versions):
    """The entries of a section of versions.yaml, in its order: {name: {field: value}}, of the fields with a text in quotes."""
    entries, inside, entry = {}, False, None
    for line in versions.splitlines():
        if not line.startswith((" ", "#")) and line.strip():
            inside = line.startswith(section + ":")
        elif inside and (m := re.fullmatch(r"  ([a-z0-9-]+):", line.split("#")[0].rstrip())):
            entry = entries.setdefault(m.group(1), {})
        elif inside and entry is not None and (m := re.match(r'    ([a-z0-9_]+): "([^"]*)"', line)):
            entry[m.group(1)] = m.group(2)
    return entries


def own_implementations(root=ROOT):
    """The adapters of versions.yaml that are OT Fabric's own stack, and so no references."""
    return list(pins("own_implementations", (root / "versions.yaml").read_text(encoding="utf-8")))


def engines(root=ROOT, wire=None):
    """The protocol engine of every adapter of versions.yaml, for each role: {adapter: {"client", "server", "own"}}. It is
    what the entry declares (engine, or engine_client and engine_server where an upstream has two), and its upstream
    without that. "own" says that the entry is one of our own stack. Two adapters with the same engine are one
    implementation of the protocol, whatever their names are. wire is {implementation: "own" or the one whose stack
    its client uses}, of the functionality matrix: an entry that declares nothing has its engine from there."""
    text, out, later = (root / "versions.yaml").read_text(encoding="utf-8"), {}, {}
    for section in ("implementations", "own_implementations"):
        for name, entry in pins(section, text).items():
            engine = entry.get("engine") or entry.get("upstream") or name
            out[name] = {"client": entry.get("engine_client") or engine, "server": entry.get("engine_server") or engine, "own": section == "own_implementations"}
            if not any(k in entry for k in ("engine", "engine_client", "upstream")) and (wire or {}).get(name, "own") != "own":
                later[name] = wire[name]
    for name, other in later.items():
        out[name]["client"] = out.get(other, {"client": other})["client"]
    return out


def engine_pair(declared, client, server):
    """(engine of the client, engine of the server) of a pair of adapters. One that declares nothing is its own engine."""
    return declared.get(client, {"client": client})["client"], declared.get(server, {"server": server})["server"]


def same_engine(declared, client, server):
    """Whether a pair has one protocol engine on both sides: it then shows that the engine agrees with itself."""
    a, b = engine_pair(declared, client, server)
    return a == b


def order(root=ROOT):
    """The adapters in the order of the Makefile: those of the matrix, and those of ADS over MQTT."""
    text = (root / "Makefile").read_text(encoding="utf-8")
    return [re.search(r"^%s \?= (.+)$" % name, text, re.M).group(1).split() for name in ("ADAPTERS", "MQTT_ADAPTERS")]


def not_evidence(results, own):
    """Why results are not recorded in the matrix: they were taken for one implementation that is not a reference, or
    one of our own is in them. A pair of our own stack with a reference is independent verification of our stack
    (evidenceClass in its results), and it is published with the run that took it; it never adds to what the
    references confirm among each other, which is all that the matrix records."""
    if results.get("gate"):
        yield "the results are those of a run for %s only (gate), not of the references among each other" % results["gate"]
    for i in results.get("implementations", []):
        if i["name"] in own:
            yield "%s (%s) is our own stack and no reference: its results are never recorded here" % (i["name"], i.get("upstream", "?"))


def anchors(path):
    """The anchors that GitHub gives the headings of a Markdown document."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if m := re.match(r"#{1,6} +(.+?) *$", line):
            yield re.sub(r"[^a-z0-9 _-]", "", m.group(1).lower()).replace(" ", "-")


def evidence_problems(root=ROOT):
    """A known difference has evidence that somebody can open: a URL, or for what only this harness observed a section
    of a document here, which has to be there."""
    for path in sorted([*(root / "tests").glob("*differences.tsv"), *root.glob("own/*/*differences.tsv")]):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            where = line.split("\t")[-1]
            document, _, anchor = where.partition("#")
            if re.fullmatch(r"https://[^\s/]+/\S+", where):
                continue
            if not re.fullmatch(r"docs/[A-Za-z0-9_/-]+\.md", document) or not (root / document).is_file() or anchor not in anchors(root / document):
                yield "%s: the evidence %s of %s is no https URL and no section of a document under docs/" % (path.relative_to(root), where, line.split("\t")[-2])


def every_pair(capabilities):
    return [(c, s) for c, a in sorted(capabilities.items()) if "clientOperations" in a for s, b in sorted(capabilities.items()) if "serverOperations" in b]


class Matrix:
    def __init__(self, root=ROOT):
        data, tests = root / "docs" / "functionality", root / "tests"
        self.root = root
        self.mqtt = read_json(data / "mqtt.json") if (data / "mqtt.json").exists() else None
        self.categories = read_json(data / "features.json")["categories"]
        self.implementations = {p.stem: read_json(p) for p in sorted((data / "implementations").glob("*.json"))}
        self.results = read_json(data / "results.json")
        self.links = read_table(tests / "features.tsv", 4)
        wire = data / "wire.json"
        self.wire = read_json(wire)["features"] if wire.exists() else {}
        self.differences = read_table(tests / "known-differences.tsv", 6)
        self.versions = (root / "versions.yaml").read_text(encoding="utf-8")
        self.engines = engines(root, {n: d.get("wire", "own") for n, d in self.implementations.items()})
        self.features = {f["id"]: (c, f) for c in self.categories for f in c["features"]}
        # A reference without cases in the matrix is one all the same: its features count for the union.
        self.adapters = {**self.results["adapters"], **{n: d["version"] for n, d in self.implementations.items() if d.get("reference")}}
        self.capabilities = self.results.get("capabilities", {})
        self.previous = read_json(data / "previous.json") if (data / "previous.json").exists() else None
        lost = tests / "lost-coverage.tsv"
        self.lost = read_table(lost, 4) if lost.exists() else []
        self.fixtures = {p.parent.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((root / "fixtures").glob("*/fixture.json"))}
        self.operations = {}  # case: (operation, fixture)
        self.acknowledged = set()  # the cases whose success shows an answer, and not that it was acted upon
        listed = tests / "exchange-only.tsv"
        self.exchange_only = read_table(listed, 2) if listed.exists() else []
        for name, fixture in (("cases.tsv", "baseline"), ("method-cases.tsv", "methods"), ("type-cases.tsv", "types"), ("file-cases.tsv", "files")):
            for row in read_table(tests / name, 4) if (tests / name).exists() else ():
                self.operations[row[0]] = (row[1], fixture)
                if row[3] in ("{}", "any") or row[3].startswith("ads-error ") or any(re.fullmatch(p, row[0]) for p, _ in self.exchange_only):
                    self.acknowledged.add(row[0])

    def cases(self, feature):
        """The recorded cases of a feature, in order."""
        patterns = [link[1] for link in self.links if link[0] == feature]
        return [c for c in self.results["cases"] if any(re.fullmatch(p, c) for p in patterns)]

    def outcomes(self, feature, role=None):
        """(client, server, outcome, case) of each case that ran and shows something about a feature, in a role or for both sides."""
        return (o for o in self.everything(feature, role) if o[2] in RAN)

    def everything(self, feature, role=None):
        """As outcomes, with the cases that did not run."""
        for f, pattern, roles, clients in self.links:
            if f != feature or roles not in ("both", role):
                continue
            for case, pairs in self.results["cases"].items():
                for key, outcome in pairs.items() if re.fullmatch(pattern, case) else ():
                    client, server = key.split(" > ")
                    if re.fullmatch(clients, client):
                        yield client, server, outcome, case

    def independent(self, client, server):
        """Whether a pair of a client and a server has two different protocol engines. The name of an adapter says
        nothing: a binding has the engine of what it binds, and one upstream can have another engine as server."""
        return not same_engine(self.engines, client, server)

    def engine_pairs(self, pairs):
        """The distinct pairs of engines among pairs of adapters: two adapters with one engine on the same side are one."""
        return sorted({engine_pair(self.engines, c, s) for c, s in pairs})

    def measurements(self, pairs):
        """The three measurements of pairs of (client, server) adapters, which are never added up: every pair that ran,
        the engines of each role, and the pairs of different engines."""
        pairs = sorted(set(pairs))
        different = [p for p in pairs if self.independent(*p)]
        return {"adapterPairs": len(pairs), "clientAdapters": len({c for c, _ in pairs}), "serverAdapters": len({s for _, s in pairs}),
                "clientEngines": sorted({engine_pair(self.engines, c, s)[0] for c, s in pairs}), "serverEngines": sorted({engine_pair(self.engines, c, s)[1] for c, s in pairs}),
                "sameEnginePairs": [p for p in pairs if not self.independent(*p)], "differentEngineAdapterPairs": len(different), "enginePairs": len(self.engine_pairs(different))}

    def pairs(self, feature):
        """The pairs of different engines for which every case that ran passes, those of them that only show an answer, and those with a known difference."""
        seen, shown = {}, set()
        for client, server, outcome, case in self.outcomes(feature):
            if self.independent(client, server):
                seen.setdefault((client, server), set()).add(outcome)
                if case not in self.acknowledged:
                    shown.add((client, server))
        good = [p for p, o in sorted(seen.items()) if o == {"pass"}]
        return [p for p in good if p in shown], [p for p in good if p not in shown], [p for p, o in sorted(seen.items()) if "known-difference" in o]

    def same_stack(self, feature):
        """The pairs with one protocol engine on both sides that have a passing case."""
        return sorted({(c, s) for c, s, outcome, _ in self.outcomes(feature) if outcome == "pass" and not self.independent(c, s)})

    def tested(self, feature, role):
        """The adapters that a passing case of the feature exercised in a role, with a peer of another implementation or not."""
        at = ROLES.index(role)
        return sorted({o[at] for o in self.outcomes(feature, role) if o[2] == "pass"})

    # ---- checks

    def gaps(self, cases):
        """The outcomes that the record lacks, or has too many."""
        rows = [{"id": "matrix." + case, "roles": dict(zip(ROLES, pair.split(" > ")))} for case, pairs in self.results["cases"].items() for pair in pairs]
        return incomplete(rows, cases, every_pair(self.capabilities))

    def schema_problems(self):
        documents = {"features": [("features.json", {"schemaVersion": "1.0", "categories": self.categories})],
                     "implementation": [(n + ".json", d) for n, d in self.implementations.items()],
                     "results": [("results.json", self.results)]}
        for kind, docs in documents.items():
            schema = read_json(ROOT / "schemas" / ("functionality-%s.schema.json" % kind))
            for name, doc in docs:
                for e in jsonschema.Draft202012Validator(schema).iter_errors(doc):
                    yield "%s: %s: %s" % (name, "/".join(map(str, e.absolute_path)), e.message[:200])

    def problems(self):
        out = list(self.schema_problems()) if jsonschema else []
        if out:
            return out
        ids = [f["id"] for c in self.categories for f in c["features"]]
        out += ["features.json: %s is there twice" % i for i in sorted({i for i in ids if ids.count(i) > 1})]
        for i, (c, f) in self.features.items():
            if not FEATURE_ID.fullmatch(i) or not i.startswith(c["id"] + "."):
                out.append("features.json: %s is no ID of category %s" % (i, c["id"]))
            if f["basis"] not in BASIS or not f["title"] or not f["mechanism"]:
                out.append("features.json: %s has no title, mechanism or basis" % i)
            if f["basis"] != "observed" and not f.get("source", "").startswith("https://"):
                out.append("features.json: %s has no source" % i)
        for name, doc in self.implementations.items():
            out += ["%s.json: %s" % (name, p) for p in self.implementation_problems(name, doc)]
        out += ["no implementations/%s.json" % a for a in self.adapters if a not in self.implementations]
        for f, pattern, role, _ in self.links:
            if role not in ("client", "both"):
                out.append("features.tsv: %s has the role %s" % (f, role))
            if f not in self.features:
                out.append("features.tsv: %s is no feature" % f)
            if not any(re.fullmatch(pattern, c) for c in self.results["cases"]):
                out.append("features.tsv: no recorded case matches %s" % pattern)
        for case in self.results["cases"]:
            if not any(re.fullmatch(p, case) for _, p, _, _ in self.links):
                out.append("features.tsv: %s belongs to no feature" % case)
        if self.results.get("fixtures", self.fixtures) != self.fixtures:
            out.append("results.json: recorded with other fixtures, run make matrix record")
        if not out:
            out += self.contradictions()
            out += self.incomparable()
            out += self.regressions()
        return out

    def regressions(self):
        """What passed in the previous release and does not now, unless tests/lost-coverage.tsv says why."""
        used = set()
        for case, pairs in self.previous["cases"].items() if self.previous else ():
            for pair, outcome in pairs.items():
                now = self.results["cases"].get(case, {}).get(pair)
                if outcome not in RAN or outcome != "pass" and now in RAN or now == "pass":
                    continue
                client, server = pair.split(" > ")
                why = [i for i, (c, s, pattern, _) in enumerate(self.lost) if re.fullmatch(c, client) and re.fullmatch(s, server) and re.fullmatch(pattern, case)]
                used.update(why)
                if not why:
                    yield "%s, %s: was %s in %s, now %s" % (case, pair, outcome, self.previous["interopVersion"], now or "not run")
        for i, row in enumerate(self.lost):
            if i not in used:
                yield "lost-coverage.tsv: nothing was lost for %s" % " ".join(row[:3])

    def implementation_problems(self, name, doc):
        if doc["implementation"] != name:
            yield "names itself %s" % doc["implementation"]
        if name in self.adapters:
            entry = re.search(r"^  %s:\n((?:    .*\n)+)" % re.escape(name), self.versions, re.M)
            pin = re.search(r'^    version: "([^"]+)"', entry.group(1), re.M) if entry else None
            if not pin or pin.group(1) != doc["version"]:
                yield "version %s is not the pin of versions.yaml" % doc["version"]
        if doc["wire"] != "own" and doc["wire"] not in self.implementations:
            yield "wire %s is no implementation" % doc["wire"]
        missing, extra = self.features.keys() - doc["features"].keys(), doc["features"].keys() - self.features.keys()
        if missing or extra:
            yield "missing %s, unknown %s" % (sorted(missing), sorted(extra))
        for i in sorted(self.features.keys() & doc["features"].keys()):
            for role in ROLES:
                cell = doc["features"][i].get(role)
                if not cell or cell.get("status") not in STATUS:
                    yield "%s has no status for the %s" % (i, role)
                    continue
                offered = cell["status"] in ("supported", "partial", "raw")
                if (cell["status"] == "raw") != (cell["status"] in ("partial", "raw") and cell.get("access") == "low"):
                    yield "%s of the %s: raw is what only a low-level function reaches" % (i, role)
                if offered and not (cell.get("api") and cell.get("evidence") and cell.get("access") in ("high", "low")):
                    yield "%s of the %s has no api, evidence or access" % (i, role)
                if cell["status"] in ("partial", "raw") and not (cell.get("note") or cell.get("deviation")):
                    yield "%s of the %s is %s without a note" % (i, role, cell["status"])
                if cell.get("verification") not in (None, *VERIFICATION):
                    yield "%s of the %s has an unknown verification" % (i, role)
                if cell.get("verification") in LEVELS and not cell.get("testEvidence"):
                    yield "%s of the %s is verified without testEvidence" % (i, role)
                gap = self.gap(name, i, role)
                if gap == {} or gap is None and "gap" in cell:
                    yield "%s of the %s %s" % (i, role, "is not whole, and needs a gap with the reason" if gap == {} else "has a gap that does not belong there")
                aspects = self.parts(i, role)
                if aspects and offered and (cell.get("aspects", {}).keys() != set(aspects) or not set(cell["aspects"].values()) <= STATUS.keys()):
                    yield "%s of the %s needs the aspects %s" % (i, role, ", ".join(aspects))

    def parts(self, feature, role):
        """What the feature consists of in that role: of its own, or for the clients that of its category. None when it is one thing."""
        category, f = self.features[feature]
        return f.get("aspects", {}).get(role) or (category.get("aspects") if role == "client" else None)

    def incomparable(self):
        """Two parts of a feature say nothing about each other, unless it is known what they are. And what a reference has in a role has a meaning there."""
        here = [n for n in self.names() if n in self.adapters]
        for i in self.features:
            if self.features[i][1]["basis"] == "extension":
                continue
            for role in ROLES:
                best = max((self.rank(n, i, role) for n in here), default=0)
                for name in (n for n in self.names() if n not in self.adapters):
                    if best == self.rank(name, i, role) == 1 and not self.parts(i, role):
                        yield "%s of the %s is partial for %s and for the references: it needs aspects" % (i, role, name)
                    if best and self.implementations[name]["features"][i][role]["status"] == "not-applicable":
                        yield "%s of the %s is not-applicable for %s, and a reference has it" % (i, role, name)

    def contradictions(self):
        """A test that passes shows support, whatever the data says."""
        for i in self.features:
            for role in ROLES:
                for name in self.tested(i, role):
                    cell = self.implementations[name]["features"][i][role]
                    if cell["status"] in ("unsupported", "unverified", "not-applicable") and not cell.get("adapterCode"):
                        yield "%s: the %s of %s passes its cases, but is %s" % (i, role, name, cell["status"])

    def evidence(self, name, feature, role):
        """What stands behind a cell, each letter on its own: see HEAD."""
        cell = self.implementations[name]["features"][feature][role]
        at, outcomes = ROLES.index(role), [o for o in self.outcomes(feature, role) if o[2] == "pass"]
        ran, level = any(o[at] == name for o in outcomes), self.level(name, feature, role)
        return " ".join(letter for letter, there in (
            ("D", self.features[feature][1]["basis"] in ("documented", "header")),
            ("S", bool(cell.get("evidence"))),
            ("X", ran or cell.get("verification", "none") != "none"),
            ("W", "%s %s" % (name, role) in self.wire.get(feature, ())),
            ("O", not level and (ran or cell.get("verification") == "own")),
            (LEVELS.get(level), level),
            ("T", self.features[feature][1].get("twincat") == "yes")) if there)

    def exposes(self, name, feature, role):
        """Whether the adapter offers an operation that shows the feature, with or without a peer that has it too."""
        caps = self.capabilities.get(name, {})
        offered = caps.get(role + "Operations", ())
        for f, pattern, roles, clients in self.links:
            if f != feature or roles not in ("both", role) or role == "client" and not re.fullmatch(clients, name):
                continue
            for case, (operation, fixture) in self.operations.items():
                # <case>-readback only checks what <case> did.
                if operation in offered and "-readback" not in case and re.fullmatch(pattern, case) and (role == "client" or fixture in caps.get("fixtures", ("baseline",))):
                    return True
            if re.fullmatch(pattern, "transaction.commit") and "call" in offered:
                return True
        return False

    def level(self, name, feature, role):
        """How far independent implementations confirm a feature: a key of LEVELS, or None. A case counts as passed when it does
        with one of them, and as different when it never passes."""
        cell, at, cases = self.implementations[name]["features"][feature][role], ROLES.index(role), {}
        if name not in self.adapters:
            return cell.get("verification") if cell.get("verification") in LEVELS else None
        for o in self.everything(feature, role):
            if o[at] == name and self.independent(o[0], o[1]):
                cases.setdefault(o[3], set()).add(o[2])
        passed = {c for c, o in cases.items() if "pass" in o}
        if not passed:
            return None
        if cell.get("deviation") or any("known-difference" in o for c, o in cases.items() if c not in passed):
            return "deviations"
        if passed <= self.acknowledged:
            return "exchange"
        return "behaviour" if passed == cases.keys() and cell["status"] == "supported" else "partial"

    def metrics(self, name, role):
        """(features with a meaning, provided whole or in part, provided whole, only raw, exposed by the adapter, verified) of a role."""
        cells = {i: self.implementations[name]["features"][i][role] for i in self.features if self.features[i][1]["basis"] != "extension"}
        meant = [i for i, c in cells.items() if c["status"] != "not-applicable"]
        there = [i for i in meant if cells[i]["status"] in ("supported", "partial")]
        return (len(meant), len(there), sum(cells[i]["status"] == "supported" for i in there), sum(cells[i]["status"] == "raw" for i in meant),
                sum(self.exposes(name, i, role) for i in there) if name in self.results["adapters"] else None,
                collections.Counter(filter(None, (self.level(name, i, role) for i in there))))

    def coverage(self):
        """The section with the metrics: three questions, never one number."""
        def share(n, of):
            return "–" if n is None else "%d of %d (%d %%)" % (n, of, 100 * n // of) if of else "0 of 0"
        out = ["", "## Coverage", "", COVERAGE.rstrip("\n"), "", "| Implementation | Role | Specification | of it whole | only raw | Adapter | Behaviour | Partly | With deviations | Answer only |", "|---|---|---|---|---|---|---|---|---|---|"]
        for n in self.names():
            for role in ROLES:
                meant, there, whole, raw, exposed, verified = self.metrics(n, role)
                if meant:
                    out.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (n, role, share(there, meant), whole, raw, share(exposed, there), share(verified["behaviour"], there),
                                                                              " | ".join(str(verified[level]) for level in list(LEVELS)[1:])))
        ids = [i for i in self.features if self.features[i][1]["basis"] != "extension"]
        here = [n for n in self.names() if n in self.adapters]
        def anyone(test):
            return [sum(any(test(n, i, r) for n in here) for i in ids) for r in ROLES]
        def there(n, i, r):
            return self.implementations[n]["features"][i][r]["status"] in ("supported", "partial")
        both = sum(bool(self.pairs(i)[0]) for i in ids)
        rows = [("At least one reference provides it", anyone(there)), ("At least one adapter offers it", anyone(lambda n, i, r: there(n, i, r) and self.exposes(n, i, r))),
                ("Two different protocol engines agree on it", [both, both]), ("A TwinCAT runtime agrees", [sum(self.features[i][1].get("twincat") == "yes" for i in ids)] * 2)]
        out += ["", "All references together, of %d features:" % len(ids), "", "| | Client | Server |", "|---|---|---|"]
        out += ["| %s | %s | %s |" % (title, share(c, len(ids)), share(s, len(ids))) for title, (c, s) in rows]
        return out

    def rank(self, name, feature, role, aspect=None):
        cell = self.implementations[name]["features"][feature][role]
        return {"supported": 2, "partial": 1}.get(cell.get("aspects", {}).get(aspect) if aspect else cell["status"], 0)

    def against(self, name, feature, role, here):
        """How an implementation compares with all references together, and the parts that it lacks. The union has each part as whole as the one reference that
        has the most of it: two references with a part each have both."""
        aspects = self.parts(feature, role) or [None]
        rows = [(a, self.rank(name, feature, role, a), max(self.rank(n, feature, role, a) for n in here)) for a in aspects]
        behind, ahead = [a for a, own, best in rows if own < best], any(own > best for _, own, best in rows)
        if behind:
            return ("part" if any(own for _, own, _ in rows) else "lacks"), [a for a in behind if a]
        return "exceeds" if ahead else "matches" if any(own for _, own, _ in rows) else "nobody", []

    def gap(self, name, feature, role):
        """What a described implementation lacks of a feature, with the reason, or None. Only one with a protocol stack of its own says it."""
        doc, f = self.implementations[name], self.features[feature][1]
        cell = doc["features"][feature][role]
        if name in self.adapters or doc["wire"] != "own" or f["basis"] == "extension" or cell["status"] in ("supported", "not-applicable"):
            return None
        return cell.get("gap", {})

    def standing(self, name):
        """Where an implementation stands: the category of each feature in each role. A feature that a reference has and this one only partly is partial whatever
        the reason. One that is missing, for all or only here, counts by what it would take."""
        here, out = [n for n in self.names() if n in self.adapters], {}
        for role in ROLES:
            for i, (_, f) in self.features.items():
                cell, best = self.implementations[name]["features"][i][role], max(self.rank(n, i, role) for n in here)
                if f["basis"] == "extension" or cell["status"] == "not-applicable" and not best:
                    continue
                how, _ = self.against(name, i, role, here)
                if how in ("matches", "exceeds"):
                    unknown = any(self.implementations[n]["features"][i][role]["status"] == "unverified" for n in here)
                    kind = "parity" if best else "unknown" if unknown else "unique"
                else:
                    kind = "partial" if how == "part" else (self.gap(name, i, role) or {}).get("kind", "implementable")
                out[i, role] = kind
        return out

    def stand(self, name):
        """The five categories in numbers, what is unique, and all that is open, with the reason."""
        here, standing = [n for n in self.names() if n in self.adapters], self.standing(name)
        out = ["", "#### Where %s stands" % name, "", STAND.rstrip("\n"), "", "| Role | %s |" % " | ".join(KINDS.values()), "|---|%s" % ("---|" * len(KINDS))]
        out += ["| %s | %s |" % (role, " | ".join(str(sum(k == kind and r == role for (_, r), k in standing.items())) for kind in KINDS)) for role in ROLES]
        for kind, title in (("implementable", "Open, and implementable"), ("evidence", "Open, and waiting for evidence of the protocol"), ("on-purpose", "Left out on purpose")):
            rows = {}
            for i in self.features:
                for role in ROLES:
                    gap = self.gap(name, i, role)
                    if gap and gap["kind"] == kind:
                        rows.setdefault((i, gap["why"], tuple(n for n in here if self.rank(n, i, role) > self.rank(name, i, role))), []).append((role, STATUS[self.implementations[name]["features"][i][role]["status"]]))
            out += ["", "**%s**" % title, "", "| Feature | Role | Here | What is missing | References that have more |", "|---|---|---|---|---|"]
            out += ["| %s | %s | %s | %s | %s |" % (i, ", ".join(r for r, _ in at), " / ".join(st for _, st in at), why, ", ".join(more) or "none") for (i, why, more), at in rows.items()] or ["| none | | | | |"]
        for kind, title in (("unique", "Unique in the %s"), ("unknown", "Not established for the references, in the %s")):
            for role in ROLES:
                out += ["", "**%s**: %s." % (title % role, ", ".join(i for (i, r), k in standing.items() if r == role and k == kind) or "none")]
        return out

    def union(self):
        """How each implementation without an adapter compares with all references together."""
        here, out = [n for n in self.names() if n in self.adapters], ["", "## Against all references together", "", UNION.rstrip("\n")]
        for name in (n for n in self.names() if n not in self.adapters):
            counts, lacks, exceeds = [], [], []
            for r in ROLES:
                rows = [(i, *self.against(name, i, r, here)) for i in self.features if self.features[i][1]["basis"] != "extension"
                        and (self.implementations[name]["features"][i][r]["status"] != "not-applicable" or any(self.rank(n, i, r) for n in here))]
                counts.append("| %s | %s |" % (r, " | ".join(str(sum(how == kind for _, how, _ in rows)) for kind in ("matches", "exceeds", "part", "lacks", "nobody"))))
                for i, how, missing in rows:
                    if how in ("part", "lacks"):
                        have = [n for n in here if (any(self.rank(n, i, r, a) > self.rank(name, i, r, a) for a in missing) if missing else self.rank(n, i, r))]
                        best = ", ".join(n + (" (part)" if self.rank(n, i, r) == 1 else "") for n in have)
                        lacks.append("| %s | %s | %s | %s | %s |" % (i, r, STATUS[self.implementations[name]["features"][i][r]["status"]], ", ".join(missing), best))
                exceeds.append("In the %s it has these, or parts of them, and no reference has: %s." % (r, ", ".join(i for i, how, _ in rows if how == "exceeds") or "none"))
            out += ["", "### " + name, "", "| Role | Matches | Exceeds | Only a part of it | Lacks | Nobody has it |", "|---|---|---|---|---|---|"] + counts
            out += ["", "| Lacks, whole or in part | Role | Here | Missing parts | References that have them |", "|---|---|---|---|---|"] + lacks
            for line in exceeds:
                out += ["", line]
            if self.implementations[name]["wire"] == "own":
                out += self.stand(name)
        return out

    # ---- the generated parts of documents that people write

    def measurement_lines(self):
        """The three measurements of the matrix, as a table with what stands behind each number."""
        pairs = [p.split(" > ") for p in sorted({p for outcomes in self.results["cases"].values() for p in outcomes})]
        by = sorted
        m = self.measurements(map(tuple, pairs))
        twins = collections.defaultdict(list)
        for role, at in (("client", 0), ("server", 1)):
            for name in by({p[at] for p in pairs}):
                twins[role, self.engines.get(name, {role: name})[role]].append(name)
        shared = ["%s (%ss: %s)" % (engine, role, ", ".join(names)) for (role, engine), names in twins.items() if len(names) > 1]
        measurements = ["| Measurement | Counting rule | `make matrix` |", "|---|---|---|",
                        "| Interoperability test results | Every executed adapter pairing | %d pairs of %d client adapters and %d server adapters, %d cases each |"
                        % (m["adapterPairs"], m["clientAdapters"], m["serverAdapters"], len(self.results["cases"])),
                        "| Independent protocol engines | Each distinct engine once per role | %d client engines, %d server engines |" % (len(m["clientEngines"]), len(m["serverEngines"])),
                        "| Independent verification | Pairings between genuinely different protocol engines | %d pairs of engines, in %d of the adapter pairs; %d adapter pairs have the same engine on both sides |"
                        % (m["enginePairs"], m["differentEngineAdapterPairs"], len(m["sameEnginePairs"]))]
        if shared:
            measurements += ["", "One engine behind several adapters: %s." % "; ".join(shared)]
        if m["sameEnginePairs"]:
            measurements += ["", "The same engine on both sides: %s." % ", ".join("%s > %s" % p for p in m["sameEnginePairs"])]
        return measurements

    def blocks(self):
        """The parts between <!-- generated: NAME --> and <!-- /generated -->: every number in them follows from the recorded outcomes and versions.yaml."""
        matrix, _ = order(self.root)
        by = lambda names: sorted(names, key=lambda n: (matrix.index(n) if n in matrix else len(matrix), n))  # noqa: E731
        pairs = [p.split(" > ") for p in sorted({p for outcomes in self.results["cases"].values() for p in outcomes})]
        clients, servers = by({c for c, _ in pairs}), by({s for _, s in pairs})
        count = lambda cases, pair, *outcomes: sum(o.get(pair) in outcomes for o in cases.values())  # noqa: E731
        results = ["`make matrix` has %d cases for each of the %d pairs of a client and a server. Passes and known differences, by server:" % (len(self.results["cases"]), len(pairs)),
                   "", "| Client | %s |" % " | ".join(servers), "|---|%s" % ("---|" * len(servers))]
        mark = lambda c, s: " =" if [c, s] in pairs and not self.independent(c, s) else ""  # noqa: E731
        for c in clients:
            results.append("| %s | %s |" % (c, " | ".join("%d, %d%s" % (count(self.results["cases"], "%s > %s" % (c, s), "pass"), count(self.results["cases"], "%s > %s" % (c, s), "known-difference"), mark(c, s))
                                                        for s in servers)))
        if any(mark(c, s) for c, s in pairs):
            results += ["", "`=` marks a pair with the same protocol engine on both sides: it shows that the engine agrees with itself."]
        # What a case that did not run was missing is recorded as "dependency": not tested.
        recorded = [{"dependency": "not-tested"}.get(o, o) for outcomes in self.results["cases"].values() for o in outcomes.values()]
        results += [""] + interop_result.category_table({"`make matrix`": interop_result.summarize([{"outcome": o} for o in recorded])})
        measurements = self.measurement_lines()
        versions = ["| Adapter | Upstream | Version |", "|---|---|---|"]
        versions += ["| %s | %s | %s |" % (name, pin.get("upstream", ""), pin.get("version", "")) for name, pin in pins("implementations", self.versions).items()]
        blocks = {"results": results, "versions": versions, "measurements": measurements}
        if self.mqtt:
            ways = sorted({p for outcomes in self.mqtt["cases"].values() for p in outcomes}, key=lambda p: (len(p.split(" > ")), p.split(" > ")[0] != p.split(" > ")[-1], p))
            rows = ["| Client | Server | Way | Passes | Known differences | Unsupported by a side | Not tested, for what came before |", "|---|---|---|---|---|---|---|"]
            for pair in ways:
                way = pair.split(" > ")
                how = "Through a %s" % way[1] if len(way) == 3 else "Direct" if self.independent(way[0], way[-1]) else "Direct, same engine"
                rows.append("| %s | %s | %s | %s |" % (way[0], way[-1], how, " | ".join(str(count(self.mqtt["cases"], pair, *o)) for o in (("pass",), ("known-difference",), ("unsupported",), ("dependency", "not-tested")))))
            direct = sorted({tuple(p.split(" > ")) for outcomes in self.mqtt["cases"].values() for p in outcomes if p.count(" > ") == 1})
            mq = self.measurements(direct)
            rows += ["", "Directly over the broker, the same three measurements: adapter pairs %d; client engines %d, server engines %d; pairs of different engines %d."
                     % (mq["adapterPairs"], len(mq["clientEngines"]), len(mq["serverEngines"]), mq["enginePairs"])]
            blocks["mqtt-results"] = rows
        return {name: "\n".join(lines) + "\n" for name, lines in blocks.items()}

    def documents(self):
        """(pages, problems): the documents of DOCUMENTS with their generated parts as they should be, and the parts that are not there."""
        blocks, pages, bad = self.blocks(), {}, []
        for path, wanted in DOCUMENTS.items():
            text = (self.root / path).read_text(encoding="utf-8")
            found = [m.group(1) for m in BLOCK.finditer(text)]
            bad += ["%s: no generated part %s" % (path, name) for name in wanted if name not in blocks or found.count(name) != 1]
            bad += ["%s: %s is no generated part of it" % (path, name) for name in found if name not in wanted]
            pages[path] = BLOCK.sub(lambda m: "<!-- generated: %s -->\n\n%s\n<!-- /generated -->" % (m.group(1), blocks.get(m.group(1), "")), text)
        return pages, bad

    def stale(self):
        """What people wrote and the pins have left behind: every adapter is named where the adapters are listed, with its version where one is given."""
        matrix, mqtt = order(self.root)
        names = list(dict.fromkeys(matrix + mqtt))
        entries = pins("implementations", self.versions)
        # The engines of versions.yaml and "wire" of the matrix say the same of a client that uses the stack of another.
        declared = engines(self.root)
        for name in (n for n in names if n in self.implementations and n in declared):
            wire = self.implementations[name]["wire"]
            if wire in declared and declared[name]["client"] != declared[wire]["client"]:
                yield "%s uses the stack of %s (wire), and versions.yaml gives its client the engine %s, not %s" % (name, wire, declared[name]["client"], declared[wire]["client"])
            if wire == "own" and any(declared[name]["client"] == e["client"] for other, e in declared.items() if other != name and self.implementations.get(other, {}).get("wire") == "own"):
                yield "%s has a stack of its own (wire), and versions.yaml gives its client the engine of another adapter: %s" % (name, declared[name]["client"])
        if sorted(names) != sorted(entries):
            yield "the Makefile has the adapters %s, and versions.yaml %s" % (sorted(names), sorted(entries))
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        for name in names:
            row = re.search(r"^\| `%s` \|.*$" % re.escape(name), readme, re.M)
            # A commit after a release, as git describes it: the row has the release and the number of commits.
            version = re.fullmatch(r"(.+?)(?:-(\d+)-g[0-9a-f]+)?", entries.get(name, {}).get("version", "?"))
            if not row or any(part and part not in row.group(0) for part in version.groups()):
                yield "README.md: the table of adapters has no row for %s with its version %s" % (name, version.group(0))
            for path, prefix in NAMED.items():
                if not re.search(r"(?<![a-z0-9-])%s(?![a-z0-9-])" % re.escape(prefix + name), (self.root / path).read_text(encoding="utf-8")):
                    yield "%s does not name the adapter %s" % (path, name)

    # ---- pages

    def names(self):
        """The adapters first, then the implementations that are only described."""
        return [n for n in self.adapters if n in self.implementations] + [n for n in self.implementations if n not in self.adapters]

    def cell(self, name, feature):
        doc = self.implementations[name]["features"][feature]
        return " / ".join(STATUS[doc[r]["status"]] + ("!" if doc[r].get("deviation") else "") for r in ROLES)

    def render(self):
        pages = {"docs/FUNCTIONALITY.md": self.overview(), "docs/functionality/engines.json": json.dumps(self.derived(), indent=1) + "\n"}
        for name in self.names():
            pages["docs/functionality/%s.md" % name] = self.page(name)
        return pages

    def derived(self):
        """docs/functionality/engines.json: the engine of each side of every recorded pair, and whether it is the same
        on both. It is derived from versions.yaml and the recorded outcomes at each render, so the records stay as they
        were taken."""
        def of(cases, sides):
            keys = sorted({p for outcomes in cases.values() for p in outcomes if p.count(" > ") == sides - 1})
            pairs = {}
            for key in keys:
                c, s = key.split(" > ")[0], key.split(" > ")[-1]
                a, b = engine_pair(self.engines, c, s)
                pairs[key] = {"clientEngine": a, "serverEngine": b, "sameEngine": a == b}
            m = self.measurements((k.split(" > ")[0], k.split(" > ")[-1]) for k in keys)
            return {"pairs": pairs, "adapterPairs": m["adapterPairs"], "differentEngineAdapterPairs": m["differentEngineAdapterPairs"], "enginePairs": m["enginePairs"],
                    "clientEngines": m["clientEngines"], "serverEngines": m["serverEngines"]}
        names = [n for n in self.engines if not self.engines[n]["own"]]
        doc = {"schemaVersion": "1.0", "generated": "by make functionality from versions.yaml and the recorded outcomes: do not edit",
               "engines": {n: {"client": self.engines[n]["client"], "server": self.engines[n]["server"]} for n in names}, "matrix": of(self.results["cases"], 2)}
        if self.mqtt:
            doc["mqtt"] = {"direct": of(self.mqtt["cases"], 2), "relayed": of(self.mqtt["cases"], 3)}
        return doc

    def engine_text(self, name):
        """The column of the engines in the list of implementations."""
        d = self.implementations[name]
        if name not in self.engines:
            return "its own" if d["wire"] == "own" else "that of %s" % d["wire"]
        e = self.engines[name]
        roles = [r for r in ROLES if any(c[r]["status"] != "not-applicable" for c in d["features"].values())] or list(ROLES)
        return e["client"] if e["client"] == e["server"] or roles == ["client"] else e["server"] if roles == ["server"] else "client: %s<br>server: %s" % (e["client"], e["server"])

    def overview(self):
        names, out = self.names(), [HEAD.rstrip("\n"), ""]
        for adapter, own in pins("own_implementations", self.versions).items():
            out += [OWN % {"adapter": adapter, "build": own.get("build", "own"), "image": own.get("image", "")}, ""]
        out += ["## Implementations", "", "| Name | Version | Language | Protocol engine | Adapter here |", "|---|---|---|---|---|"]
        for n in names:
            d = self.implementations[n]
            out.append("| [%s](functionality/%s.md) | %s | %s | %s | %s |" % (n, n, d["version"], d["language"], self.engine_text(n), "yes" if n in self.results["adapters"] else "for MQTT" if n in self.adapters else "no"))
        out += ["", MEASUREMENTS.rstrip("\n"), "", *self.measurement_lines()]
        out += self.coverage()
        out += self.union()
        out += ["", "## Support", "", "Each cell is client / server."]
        for c in self.categories:
            out += ["", "### " + c["title"], "", "| Feature | Mechanism | Basis | %s |" % " | ".join(names), "|---|---|---|%s" % ("---|" * len(names))]
            for f in c["features"]:
                basis = "[%s](%s)" % (f["basis"], f["source"]) if "source" in f else f["basis"]
                out.append("| **%s**<br>%s | %s | %s | %s |" % (f["id"].partition(".")[2], f["title"], f["mechanism"], basis, " | ".join(self.cell(n, f["id"]) for n in names)))
            if c.get("aspects"):
                out += ["", "What the clients do with each type: %s. A letter in brackets is partial." % ", ".join("**%s** %s" % (ASPECT[a], a) for a in c["aspects"]),
                        "", "| Type | %s |" % " | ".join(names), "|---|%s" % ("---|" * len(names))]
                for f in c["features"]:
                    out.append("| %s | %s |" % (f["title"], " | ".join(self.aspects(n, f["id"], c["aspects"]) for n in names)))
        out += ["", "## Tests", "", TESTS.rstrip("\n")]
        own = [n for n in names if n not in self.adapters]
        for c in self.categories:
            out += ["", "### " + c["title"], "", "| Feature | Cases | Pairs of different engines that pass | Engine pairs | Answer only | Same engine only | Known differences | %sTwinCAT |" % "".join("%s | " % n for n in own),
                    "|---|---|---|---|---|---|---|%s---|" % ("---|" * len(own))]
            for f in c["features"]:
                good, answered, known = self.pairs(f["id"])
                same = [] if good or answered else self.same_stack(f["id"])
                out.append("| %s | %s | %s | %s | %s | %s | %s | %s%s |" % (f["id"].partition(".")[2], len(self.cases(f["id"])) or "none", self.by_server(good), len(self.engine_pairs(good)) or "none",
                                                               self.by_server(answered), self.by_server(same), self.by_server(known),
                                                          "".join("%s | " % self.verified(n, f["id"]) for n in own), f.get("twincat", "no")))
        return "\n".join(out) + "\n"

    def aspects(self, name, feature, aspects):
        cell = self.implementations[name]["features"][feature]["client"]
        got = cell.get("aspects", {})
        text = " ".join(ASPECT[a] if got.get(a) == "supported" else "(%s)" % ASPECT[a] for a in aspects if got.get(a) in ("supported", "partial"))
        return text or STATUS[cell["status"]]

    def verified(self, name, feature):
        doc = self.implementations[name]["features"][feature]
        return " / ".join(doc[r].get("verification", "none") if doc[r]["status"] in ("supported", "partial") else "–" for r in ROLES)

    def by_server(self, pairs):
        """`server: clients` of pairs of adapters. Clients with one engine are one witness, joined by "=": every pair is shown, and they count once."""
        servers = {}
        for client, server in pairs:
            servers.setdefault(server, {}).setdefault(engine_pair(self.engines, client, server)[0], []).append(client)
        return "<br>".join("%s: %s" % (s, ", ".join(" = ".join(c) for c in sorted(by.values()))) for s, by in sorted(servers.items())) or "none"

    def page(self, name):
        doc = self.implementations[name]
        out = ["# %s %s" % (name, doc["version"]), "", "Generated by `make functionality` from [implementations/%s.json](implementations/%s.json): do not edit. The words are explained in [FUNCTIONALITY.md](../FUNCTIONALITY.md)." % (name, name)]
        if doc.get("revision"):
            out += ["", "Read at revision `%s`." % doc["revision"]]
        if doc.get("notes"):
            out += ["", doc["notes"]]
        if name not in self.adapters:
            out += ["", NOT_RUN_HERE]
        for role in ROLES:
            rows = [(i, c[role]) for i, c in doc["features"].items() if c[role]["status"] != "not-applicable"]
            if not rows:
                continue
            out += ["", "## %s" % role.capitalize(), "", "| Feature | Library | Adapter here | Function | Evidence | Shown by | Deviation | Note |", "|---|---|---|---|---|---|---|---|"]
            for i, cell in sorted(rows, key=lambda r: list(self.features).index(r[0])):
                adapter = "–" if name not in self.results["adapters"] else "offered" if self.exposes(name, i, role) else "unsupported"
                out.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (i, cell["status"], adapter, code(cell.get("api")), text(cell.get("evidence")),
                                                                self.evidence(name, i, role), text(cell.get("deviation")), text(cell.get("note"))))
        return "\n".join(out) + "\n"


def text(value):
    return str(value or "").replace("|", "\\|").replace("<", "&lt;").replace("\n", " ")


def code(value):
    return "`%s`" % str(value).replace("|", "\\|").replace("`", "'").replace("\n", " ") if value else ""


ASPECT = {"describe": "D", "read": "R", "decode": "C", "encode": "E", "write": "W"}
# The documents that people write, with the parts that are generated in them.
DOCUMENTS = {"README.md": ("results", "measurements"), "docs/COMPATIBILITY.md": ("versions", "results", "measurements", "mqtt-results")}
BLOCK = re.compile(r"<!-- generated: ([a-z-]+) -->\n.*?<!-- /generated -->", re.S)
# The documents that list the adapters by name.
NAMED = {"AGENTS.md": "", "docs/CAPABILITIES.md": "", "docs/COMPATIBILITY.md": "", "THIRD_PARTY_NOTICES.md": "ads-interop-", ".github/workflows/upstream.yml": ""}

HEAD = """# Functionality

What ADS has, which implementation supports it, and what was tested. Generated by `make functionality` from [docs/functionality](functionality/README.md) and the recorded outcomes of `make matrix`: do not edit.

**Support and tests are two things.** Support is what the source of a pinned version shows. Only the tests below show that two implementations agree. **No TwinCAT runtime was tested.**

| Word | Meaning |
|---|---|
| yes | The library provides it |
| part | A subset; the page of the implementation says which |
| raw | No function for it. The library can carry it: its public low-level function sends what the caller packs and gives back what the caller unpacks. This is not counted as provided |
| no | Confirmed absent |
| ? | Not established |
| – | Not applicable: there is no such role, or the feature means nothing for it |
| ! | It is there, and differs from what Beckhoff documents or from the others; the page of the implementation says how |

What stands behind a cell, on the page of each implementation. The letters are independent of each other, not steps:

| Letter | Meaning |
|---|---|
| D | Documented: Beckhoff describes the feature or publishes code for it |
| S | Read in the source of the pinned version |
| X | Executed: a test ran it and passed |
| W | Seen on the wire, in recorded requests |
| O | Passed only with its own protocol engine on the other side, so not independently verified |
| C | **Functional behaviour** confirmed by another implementation: every case of the feature passes with at least one, and shows an effect or a value |
| P | **Partly** confirmed: what ran passes, and other cases of the feature did not run, or the library has a subset |
| K | Confirmed **with known deviations**: some cases pass, and others never did with any other implementation, or the page names a deviation. The fault can be on either side |
| R | **Request and answer** only: another implementation accepts the message, and no case shows that it was acted upon |
| T | Agreed with a TwinCAT runtime |

The basis of a feature is `documented` when a page or manual of Beckhoff describes it, `header` when only published code or packages of Beckhoff do, `observed` when it is known from other implementations or recordings, and `extension` when it is not from Beckhoff.
"""

OWN = ("**OT Fabric's own stack is not counted here.** It runs behind the same contract as the adapter `%(adapter)s` (`%(image)s`), built from "
       "[%(build)s](../%(build)s/README.md), with the same cases, against every reference and against itself. What such a result is worth depends on its pair, and on the protocol engine "
       "that each side declares, not on the name of an adapter: with another engine on the other side it is independent verification of the own stack "
       "(`\"evidenceClass\": \"independent\"`), and with the same engine on every side, the own stack or a wrapper around it, it is internal (`\"evidenceClass\": \"internal\"`). "
       "Recorded device traffic is a third category, apart from both: it says what a device sent, not whether two live implementations agree. None of the three is recorded here. The results say `\"gate\": \"%(adapter)s\"`, go to `reports/gate`, and `make record` "
       "refuses them, so none of them is in a table, a count or a letter of this page or of the pages below, and `%(adapter)s` is never one of the independent implementations "
       "that confirm a feature. They are published with the run that took them: in the summary and the artefacts of the workflow of [%(build)s](../%(build)s/README.md).")

NOT_RUN_HERE = ("**Not run here.** This implementation has no adapter among the references. What the columns `Evidence` and `Shown by` say comes from the tests of its own repository, "
                "in `verification` and `testEvidence` of the file above: that repository supplies them, and no case that is recorded here stands behind this page. "
                "Runs of OT Fabric's own stack behind the contract of this repository are reported apart, with the run that took them, and are not recorded here either.")

MEASUREMENTS = """Three things are counted, each by its own rule, and never added up. Adapters that share an engine, as a binding, a wrapper or another version of one library, are all run and all shown: they are compatibility evidence of their own. They count once where independent verification is counted.
"""

TESTS = """Each line has the number of cases of this repository for the feature, and the pairs of adapters with different protocol engines for which all of them that ran pass, as `server: clients`. Clients joined by `=` have one engine: both ran and both are shown, and they are one witness. `Engine pairs` counts the distinct pairs of engines among them, which is the number that says how often the feature was verified independently. `Same engine only` has the pairs that pass when no pair of different engines does, and `Answer only` those where the other side accepts the request and no case shows an effect. Same engine only shows that an engine agrees with itself, and nothing more. The engine of each side is what `versions.yaml` declares, for each role: a binding has the engine of the library it binds, and a server of another origin is an engine of its own. For the implementations without an adapter here, `client / server` says how their own repositories test them: the four levels against another implementation, `own` only against themselves.
"""


UNION = """The union is what at least one reference provides, whole or in part. Where they have different parts of a feature, each part is compared on its own: the union has all of them, and an implementation that lacks one does not match. Raw access counts for nobody. Matching says that the feature is there to the same extent, not that it was tested: that is in [Tests](#tests).
"""

KINDS = {"parity": "Full parity", "partial": "Partial support", "implementable": "Missing but implementable", "evidence": "Missing protocol evidence", "on-purpose": "Left out on purpose",
         "unique": "Unique here", "unknown": "Not established"}

STAND = """Each known ADS feature is in one of these for each role. OT Fabric extensions are left out.

- **Full parity**: it has all that any reference has of it, or more.
- **Partial support**: it has a part, and a reference has more.
- **Missing but implementable**: Beckhoff describes it, or another implementation shows it.
- **Missing protocol evidence**: known by name or number only. It is not guessed: a recording of a device or a description would open it.
- **Left out on purpose**: a decision, with the reason below.
- **Unique here**: no reference has any of it. That is no proof that it is right: [Tests](#tests) says who confirmed it.
- **Not established**: it is here, and whether a reference has it is not known.

The lists below also have the features that are there in part, with what they lack.
"""


COVERAGE = """Three questions, each with an answer of its own. OT Fabric extensions are left out.

- **Specification**: how many of the known ADS features the library provides, whole or in part. What is only `raw` has a column of its own.
- **Adapter**: how many of those its adapter here offers in an operation that a case uses.
- **Behaviour**, **partly**, **with deviations**, **answer only**: how far tests with independent implementations confirm those. A feature is in one of the four at most, and only the first says that it works. They are the letters C, P, K and R below, and are never added up. For an implementation without an adapter, its own repository says so.
"""


def digest(results, capabilities=None, fixtures=None):
    """The part of a results.json that is recorded: who is there, what it offers, and the outcome of every case for every pair. One that did not run is unsupported
    (a side does not declare it), dependency (a case before it did not do its part) or not-tested (no such fixture)."""
    adapters, cases = {}, {}
    for i in results["implementations"]:
        adapters[i["name"]] = i["version"]
    for r in results["results"]:
        case = cases.setdefault(r["id"].partition(".")[2], {})
        why = r.get("reason", "").partition(":")[0]
        way = [r["roles"][k] for k in ("client", "through", "server") if k in r["roles"]]  # what stood between the two is part of the pair
        case[" > ".join(way)] = "dependency" if r["outcome"] == "not-tested" and why == "dependency" else r["outcome"]
    doc = {"schemaVersion": "1.0"}
    for key, field in (("interopVersion", "interopVersion"), ("contractVersion", "contractVersion")):
        if field in results:
            doc[key] = results[field]
    if fixtures is not None:
        doc["fixtures"] = fixtures
    if capabilities is not None:
        doc["capabilities"] = {n: {k: c[k] for k in ("clientOperations", "serverOperations", "fixtures") if k in c} for n, c in sorted(capabilities.items())}
    return {**doc, "adapters": dict(sorted(adapters.items())), "cases": {c: dict(sorted(v.items())) for c, v in sorted(cases.items())}}


def differences(old, new):
    for case in sorted(old["cases"].keys() | new["cases"].keys()):
        a, b = old["cases"].get(case, {}), new["cases"].get(case, {})
        for pair in sorted(a.keys() | b.keys()):
            if a.get(pair) != b.get(pair):
                yield "%s, %s: recorded %s, now %s" % (case, pair, a.get(pair), b.get(pair))
        if (case in old["cases"]) != (case in new["cases"]):
            yield "%s: %s" % (case, "is new" if case in new["cases"] else "is gone")
    for key in ("contractVersion", "fixtures", "capabilities", "adapters"):
        if old.get(key) != new.get(key):
            yield "%s: recorded %s, now %s" % (key, old.get(key), new.get(key))


def main(argv):
    if len(argv) not in (1, 2) or argv[0] not in ("check", "render", "record", "compare") or (argv[0] in ("record", "compare")) != (len(argv) == 2):
        print(__doc__, file=sys.stderr)
        return 2
    if len(argv) == 2:
        path = pathlib.Path(argv[1])
        results = read_json(path)
        fixtures = {p.parent.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT / "fixtures").glob("*/fixture.json"))}
        new = digest(results, read_json(path.with_name("capabilities.json")), fixtures)
        bad = list(not_evidence(results, own_implementations())) + list(incomplete(results["results"], every_case(ROOT), every_pair(new["capabilities"])))
        if argv[0] == "record":
            bad += interop_result.problems(results)
            if not bad:
                (DATA / "results.json").write_text(json.dumps(new, indent=1) + "\n", encoding="utf-8")
        else:
            bad += differences(read_json(DATA / "results.json"), new)
    else:
        matrix = Matrix()
        bad = matrix.problems() + list(matrix.gaps(every_case(ROOT)))
        if not bad:
            documents, bad = matrix.documents()
            bad += [] if argv[0] == "render" else [*matrix.stale(), *evidence_problems()]
        if not bad:
            for path, page in {**matrix.render(), **documents}.items():
                if argv[0] == "render":
                    (ROOT / path).write_text(page, encoding="utf-8")
                elif not (ROOT / path).exists() or (ROOT / path).read_text(encoding="utf-8") != page:
                    bad.append("%s is not up to date: run make functionality" % path)
    for line in bad:
        print("FAIL " + line, file=sys.stderr)
    if not bad:
        print("ok   functionality: %s" % argv[0])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
