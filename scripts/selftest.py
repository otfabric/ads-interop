#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests the adapter images against the container contract and each other.

    scripts/selftest.py smoke  <adapter>...   the contract, one adapter at a time
    scripts/selftest.py matrix <adapter>...   tests/cases.tsv: every client against
                                              every server among the adapters, and
                                              tests/method-cases.tsv with the
                                              fixture "methods", and the scenarios
                                              of docs/TRANSACTIONS.md

The images are ${REGISTRY}/ads-interop-<adapter>:${VERSION}. The outcome goes to
reports/<mode>/results.json (interop-result-v1); every document is checked
against schemas/ when the jsonschema package is installed, and
REQUIRE_SCHEMA=1 makes the package mandatory.

Every pair of client and server has a server of its own, so writes do not
collide, and every container an address of its own (REQUIREMENTS.md R7).
"""

import concurrent.futures
import json
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

import fixture
import interop_result
import transactions

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = os.environ.get("REGISTRY", "ghcr.io/otfabric")
VERSION = os.environ.get("VERSION", "dev")
RUN = "ads-interop-%d" % os.getpid()
DOC, TYPES = fixture.load(ROOT / "fixtures/baseline/fixture.json")
SYMBOLS = {s["name"]: s for s in fixture.symbols(DOC, TYPES)}
EXIT = {"ads-error": 1, "unsupported": 3, "timeout": 4, "protocol-error": 5, "connect-failed": 6}
# What the library of a client does not give for identify (docs/CAPABILITIES.md);
# there the adapter has to say null, and nowhere else.
NOT_IDENTIFIED = {"adslib": ("name", "version"), "ads-async": ("version",)}
SERVER_IP, CLIENT_IP = 10, 110  # of the first pair; the next ones count up


def image(adapter):
    return "%s/ads-interop-%s:%s" % (REGISTRY, adapter, VERSION)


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
    rows = []
    for line in (ROOT / "tests" / name).read_text().splitlines():
        if line and not line.startswith("#"):
            row = line.split("\t")
            if len(row) != columns:
                raise SystemExit("tests/%s: %r has %d columns, not %d" % (name, row[0], len(row), columns))
            rows.append(row)
    return rows


def data(word):
    """data:<symbol>[=<JSON>] -> hex"""
    name, _, value = word.removeprefix("data:").partition("=")
    symbol = next(s for s in DOC["symbols"] if s["name"] == name)
    return fixture.encode(TYPES, symbol["type"], json.loads(value) if value else symbol["value"]).hex()


def sum_item(word):
    """An item of a sum command: at:<symbol> reads it, to:<symbol>=<hex> writes it."""
    kind, _, rest = word.partition(":")
    name, _, value = rest.partition("=")
    if kind == "at":
        return "%(indexGroup)d:%(indexOffset)d:%(size)d" % SYMBOLS[name]
    if kind == "to":
        return "%d:%d:%s" % (SYMBOLS[name]["indexGroup"], SYMBOLS[name]["indexOffset"], value)
    return word


def arguments(text):
    out = []
    for word in [] if text == "-" else text.split(" "):
        if word.startswith("size:"):
            out.append(str(SYMBOLS[word[5:]]["size"]))
        elif word.startswith("data:"):
            out.append(data(word))
        elif "," in word:
            out.append(",".join(sum_item(w) for w in word.split(",")))
        elif word.startswith("at:"):
            s = SYMBOLS[word[3:]]
            out += ["--index-group", str(s["indexGroup"]), "--index-offset", str(s["indexOffset"])]
        else:
            out.append(word)
    return out


def expected(text):
    """(exit status, result or None, ADS error or None)"""
    code, _, number = text.partition(" ")
    if code in EXIT:
        return EXIT[code], None, int(number) if number else None
    if text == "symbols":
        return 0, {"symbols": list(SYMBOLS.values())}, None
    if text.startswith("data:"):
        return 0, {"data": data(text)}, None
    if text.startswith("value:"):
        return 0, {"value": next(s for s in DOC["symbols"] if s["name"] == text[6:])["value"]}, None
    return 0, json.loads(text), None


def mismatch(want, operation, adapter, status, stdout):
    """Why an answer is not the expected one, or None."""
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
    if operation == "identify" and want[1]:
        want = (want[0], {**want[1], **dict.fromkeys(NOT_IDENTIFIED.get(adapter, ()))}, want[2])
    if got[1] and "symbols" in got[1]:  # the order is not part of the contract
        got[1]["symbols"].sort(key=lambda s: (s["indexGroup"], s["indexOffset"]))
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
        doc = {"schemaVersion": "1.0", "repository": "otfabric/ads-interop",
               "interopVersion": interop_result.version_field(ROOT, "interop_version"),
               "contractVersion": interop_result.version_field(ROOT, "contract_version"),
               "gitSha": interop_result.git_sha(str(ROOT)), "startedAt": self.started, "finishedAt": interop_result.now(),
               "host": interop_result.host(), "implementations": implementations, "waivers": list(self.waivers.values()),
               "reproduce": "VERSION=%s scripts/selftest.py %s %s" % (VERSION, self.suite, " ".join(adapters)),
               "results": sorted(self.rows, key=lambda r: (sorted(r["roles"].items()), r["id"]))}
        out = ROOT / "reports" / self.suite
        out.mkdir(parents=True, exist_ok=True)
        interop_result.write(out / "results.json", doc)
        bad = interop_result.schema_errors(doc) + interop_result.problems(doc, floor)
        print("%s: %s" % (self.suite, ", ".join("%d %s" % (n, o) for o, n in doc["summary"].items() if n)))
        for line in bad:
            print("FAIL " + line)
        return 1 if bad else 0


# ---- matrix ------------------------------------------------------------------

def client_command(net, name, adapter, ip, server_ip, operation, args):
    base = {"--host": net.prefix + str(server_ip), "--target-netid": DOC["netId"], "--target-port": str(DOC["adsPort"]),
            "--local-netid": net_id(ip)}
    flat = [w for pair in base.items() for w in pair]
    return ["run", "--rm", "--name", name, "--read-only", "--network", net.name, "--ip", net.prefix + str(ip),
            image(adapter), "client", operation, *flat, *args]


def net_id(ip):
    return "192.0.2.%d.1.1" % ip


def start_server(net, adapter, ip, client_ips, *args):
    name = "%s-server-%d" % (RUN, ip)
    routes = [w for c in client_ips for w in ("--route", "%s=%s%d" % (net_id(c), net.prefix, c))]
    docker("run", "-d", "--name", name, "--read-only", "--tmpfs", "/run/ads-interop:uid=10001", "--network", net.name,
           "--ip", net.prefix + str(ip), image(adapter), "server", *routes, *args)
    deadline = time.monotonic() + 60
    while docker("exec", name, "test", "-f", "/run/ads-interop/ready", check=False).returncode:
        running = docker("inspect", "-f", "{{.State.Running}}", name).stdout.strip()
        if running != "true" or time.monotonic() > deadline:
            raise RuntimeError("%s does not get ready: %s" % (adapter, docker("logs", name).stderr[-500:]))
        time.sleep(0.1)
    return name


def pair(net, results, caps, client, server, n, cases, known, *server_args):
    ip, server_ip = CLIENT_IP + n, SERVER_IP + n
    roles = {"client": client, "server": server}
    name = start_server(net, server, server_ip, [ip], *server_args)
    not_done = set()
    for rid, operation, args, expectation in cases:
        start = time.monotonic()
        # <case>-readback checks what <case> wrote.
        if rid.partition("-readback")[0] in not_done:
            results.add(rid, roles, "unsupported", start, "nothing was written")
            continue
        if operation not in caps[client]["clientOperations"]:
            not_done.add(rid)
            results.add(rid, roles, "unsupported", start, "%s does not declare %s" % (client, operation))
            continue
        if operation not in caps[server]["serverOperations"]:
            not_done.add(rid)
            results.add(rid, roles, "unsupported", start, "the server of %s does not declare %s" % (server, operation))
            continue
        if rid == "error.timeout":
            docker("pause", name)
        command = client_command(net, "%s-client-%d" % (RUN, ip), client, ip, server_ip, operation, arguments(args))
        try:
            p = docker(*command, check=False)
        except subprocess.TimeoutExpired:
            docker("rm", "-f", "%s-client-%d" % (RUN, ip), check=False)
            results.add(rid, roles, "fail", start, "still running after 60 s")
            continue
        if p.returncode >= 125:
            results.add(rid, roles, "infra-error", start, p.stderr.strip()[-300:] or "docker exit %d" % p.returncode)
            continue
        bad = mismatch(expected(expectation), operation, client, p.returncode, p.stdout)
        difference = next((k for k in known if k[0] == client and k[1] == server and re.fullmatch(k[2], rid)), None)
        if not difference:
            results.add(rid, roles, "fail" if bad else "pass", start, bad)
            continue
        other = mismatch(expected(difference[3]), operation, client, p.returncode, p.stdout)
        waiver = {"id": "%s.%s" % (difference[4], client), "scope": "client@" + client, "evidence": difference[5], "reproduced": other is None}
        results.waivers[waiver["id"]] = waiver
        if other is None:
            results.add(rid, roles, "known-difference", start, difference[3], waiver["id"])
        else:
            results.add(rid, roles, "fail" if bad else "pass", start, bad)
    docker("unpause", name, check=False)


def scenario(net, results, client, server, n, test):
    """One scenario of transactions.py, with a server of its own."""
    ip, server_ip, start = CLIENT_IP + n, SERVER_IP + n, time.monotonic()
    roles, rid = {"client": client, "server": server}, transactions.name(test)
    name = start_server(net, server, server_ip, [ip], "--fixture", "transactions")

    def run(operation, *flags):
        p = docker(*client_command(net, "%s-client-%d" % (RUN, ip), client, ip, server_ip, operation, flags), check=False)
        if p.returncode >= 125:
            raise RuntimeError(p.stderr.strip()[-300:])
        doc = json.loads(p.stdout)
        bad = schema_error("ads-result.schema.json", doc)
        if bad:
            raise transactions.Failed(bad)
        return p.returncode, doc
    try:
        test(transactions.Bench(run))
        results.add(rid, roles, "pass", start)
    except (transactions.Failed, ValueError, KeyError) as e:
        results.add(rid, roles, "fail", start, "%s: %s" % (type(e).__name__, e))
    docker("rm", "-f", name, check=False)


def matrix(adapters):
    caps = {a: capabilities(a) for a in adapters}
    cases, known = table("cases.tsv", 4), table("known-differences.tsv", 6)
    methods = table("method-cases.tsv", 4)
    results = Results("matrix")
    for a in adapters:
        if caps[a]["roles"]["server"] and "serverOperations" not in caps[a]:
            raise SystemExit("%s: a server without serverOperations" % a)
    pairs = [(c, s) for s in adapters if caps[s]["roles"]["server"] for c in adapters if caps[c]["roles"]["client"]]
    with Network(RUN) as net, concurrent.futures.ThreadPoolExecutor(min(8, os.cpu_count() or 4)) as pool:
        jobs = {pool.submit(pair, net, results, caps, c, s, n, cases, known): (c, s) for n, (c, s) in enumerate(pairs)}
        n = len(pairs)
        for c, s in pairs:
            missing = [a for a, key in ((c, "clientOperations"), (s, "serverOperations")) if "call" not in caps[a][key]]
            if not missing:
                jobs[pool.submit(pair, net, results, caps, c, s, n, methods, known, "--fixture", "methods")] = (c, s)
                n += 1
                for test in transactions.SCENARIOS:
                    jobs[pool.submit(scenario, net, results, c, s, n, test)] = (c, s)
                    n += 1
            for test in transactions.SCENARIOS if missing else ():
                results.add(transactions.name(test), {"client": c, "server": s}, "unsupported", time.monotonic(), "%s does not declare call" % missing[0])
            for case in methods if missing else ():
                results.add(case[0], {"client": c, "server": s}, "unsupported", time.monotonic(), "%s does not declare call" % missing[0])
        for job in concurrent.futures.as_completed(jobs):
            if job.exception():
                c, s = jobs[job]
                results.add("harness", {"client": c, "server": s}, "infra-error", time.monotonic(), str(job.exception()))
    return results.finish(caps, floor=20 * len(pairs))


# ---- smoke -------------------------------------------------------------------

ADDRESS = ["--host", "127.0.0.1", "--target-netid", "192.0.2.1.1.1", "--target-port", "25000", "--local-netid", "192.0.2.2.1.1"]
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


def smoke_one(net, results, adapter, n):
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
    case("version.output", lambda: run("version").stdout.split()[:1] != [adapter] and "does not start with its name")
    case("fixture.output", lambda: run("print-fixture").stdout != (ROOT / "fixtures/baseline/fixture.json").read_text() and "another fixture")
    case("fixture.unknown", lambda: run("print-fixture", "nonsense").returncode != 1 and "want exit 1")
    case("image.user", lambda: shell("id -u") != "10001" and "does not run as 10001")
    case("image.licenses", lambda: shell("test -s /licenses/ads-interop/LICENSE && ls /licenses | wc -l") in ("", "0", "1") and "no licences in /licenses")
    for rid, args in USAGE.items():
        if rid not in ("usage.command", "usage.operation") and args[1] not in caps["clientOperations"]:
            if "identify" not in caps["clientOperations"] or args[1] != "state":
                continue  # an operation is unsupported, whatever its flags
            args = ["client", "identify", *args[2:]]
        def usage(args=args):
            p = run(*args)
            return (p.returncode != 2 or p.stdout) and "want exit 2 and nothing on stdout, got %d %r" % (p.returncode, p.stdout[:200])
        case(rid, usage)
    for operation in sorted({c[1] for c in table("cases.tsv", 4) + table("method-cases.tsv", 4)} - set(caps["clientOperations"])):
        case("unsupported." + operation, lambda o=operation: mismatch((3, None, None), o, adapter, *(lambda p: (p.returncode, p.stdout))(run("client", o))))
    if not caps["roles"]["server"]:
        case("unsupported.server", lambda: run("server").returncode != 3 and "want exit 3")
        return

    def lifecycle():
        name = start_server(net, adapter, SERVER_IP + n, [])
        deadline = time.monotonic() + 30
        while (health := docker("inspect", "-f", "{{.State.Health.Status}}", name).stdout.strip()) != "healthy" and time.monotonic() < deadline:
            time.sleep(0.5)
        start = time.monotonic()
        docker("stop", "-t", "15", name)
        code = docker("inspect", "-f", "{{.State.ExitCode}}", name).stdout.strip()
        lines = [json.loads(line)["event"] for line in docker("logs", name).stdout.splitlines()]
        if health != "healthy":
            return "health is %s" % health
        if code != "0" or time.monotonic() - start > 10:
            return "SIGTERM: exit %s after %.0f s" % (code, time.monotonic() - start)
        return lines != ["ready", "stopped"] and "events are %s" % lines
    case("server.lifecycle", lifecycle)
    if "identify" in caps["serverOperations"]:
        case("server.malformed-datagrams", lambda: malformed_datagrams(start_server(net, adapter, CLIENT_IP + n, [])))
    if "call" in caps["serverOperations"]:
        def fixtures():
            for path in sorted((ROOT / "fixtures").glob("*/fixture.json")):
                docker("rm", "-f", start_server(net, adapter, CLIENT_IP + n, [], "--fixture", path.parent.name))
        case("server.fixtures", fixtures)
    case("server.usage", lambda: run("server", "--route", "nonsense").returncode != 2 and "want exit 2")
    case("server.unknown-fixture", lambda: run("server", "--fixture", "nonsense").returncode != 2 and "want exit 2")


def smoke(adapters):
    results = Results("smoke")
    with Network(RUN) as net, concurrent.futures.ThreadPoolExecutor(4) as pool:
        for job in [pool.submit(smoke_one, net, results, a, n) for n, a in enumerate(adapters)]:
            job.result()
    return results.finish({a: capabilities(a) for a in adapters}, floor=15 * len(adapters))


def main(argv):
    if len(argv) < 2 or argv[0] not in ("smoke", "matrix"):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        import jsonschema  # noqa: F401
    except ImportError:
        if os.environ.get("REQUIRE_SCHEMA"):
            raise SystemExit("REQUIRE_SCHEMA is set, but there is no jsonschema package")
        print("note: no jsonschema package, documents are not checked against schemas/")
    return {"smoke": smoke, "matrix": matrix}[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
