#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Records what the clients put on the wire.

    scripts/wire.py <adapter>...   writes docs/functionality/wire.json

Every client runs its operations of tests/cases.tsv against every server, through
a relay that copies the bytes and prints each AMS packet. From these packets
come the features that were seen on the wire, and the cycle time and the maximum
delay as each client sends them: all are asked for 100 ms and 200 ms. How far
apart the samples of a cyclic subscription are shows how the server took that:
by its own time stamps, and by when their packets came by.

The relay reads the packets with its own few lines, from Beckhoff's description
of the AMS header, and changes nothing.
"""

import concurrent.futures
import json
import os
import statistics
import struct
import subprocess
import sys

import selftest

RELAY = r"""
import socket, sys, threading, time
def copy(a, b, way):
    data = b""
    try:
        while part := a.recv(65536):
            b.sendall(part)
            data += part
            while len(data) >= 6 and len(data) >= 6 + (n := int.from_bytes(data[2:6], "little")):
                sys.stdout.write("%s %d %s\n" % (way, time.monotonic_ns(), data[6:6 + n].hex()))
                data = data[6 + n:]
    except OSError:
        pass
    for s in (a, b):
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
listener = socket.create_server(("0.0.0.0", 48898))
sys.stdout.write("ready\n")
while True:
    client = listener.accept()[0]
    server = socket.create_connection((sys.argv[1], 48898))
    for way in ((client, server, ">"), (server, client, "<")):
        threading.Thread(target=copy, args=way, daemon=True).start()
"""
PYTHON = "ads-async"  # an image with an interpreter
CYCLE_MS, DELAY_MS, SAMPLES = 100, 200, 12
# plc4x has to load the symbols of a device to know a name, which fails with
# every server here, so it never comes to a subscription. It subscribes to its own
# form of an address too, which shows that request. It has no maximum delay but 0.
BY_ADDRESS = {"plc4x"}
COMMANDS = {1: "command.device-info", 2: "command.read", 3: "command.write", 4: "command.read-state", 5: "command.write-control",
            6: "command.add-notification", 7: "command.delete-notification", 8: "command.notification", 9: "command.read-write"}
# Index groups that are a feature of their own, by command.
GROUPS = {
    (9, 0xF003): "symbol.handle-get", (2, 0xF005): "symbol.handle-read", (3, 0xF005): "symbol.handle-write", (3, 0xF006): "symbol.handle-release",
    (9, 0xF004): "symbol.value-by-name", (9, 0xF007): "symbol.info-by-name", (9, 0xF009): "symbol.info-by-name-ex", (2, 0xF008): "symbol.version",
    (2, 0xF00B): "symbol.upload", (2, 0xF00C): "symbol.upload-info", (2, 0xF00F): "symbol.upload-info2",
    (2, 0xF00E): "type-table.upload", (9, 0xF011): "type-table.by-name",
    (9, 0xF080): "sum.read", (9, 0xF081): "sum.write", (9, 0xF082): "sum.read-write", (9, 0xF083): "sum.read-ex", (9, 0xF084): "sum.read-ex2",
    (9, 0xF085): "sum.add-notification", (9, 0xF086): "sum.delete-notification",
}
MODES = {3: "notification.cyclic", 4: "notification.on-change"}


def packets(log):
    """(way, ns, command, invoke ID, error, payload) of each packet of a relay."""
    for line in log.splitlines():
        way, at, data = line.split() if line[:1] in ("<", ">") else ("", 0, "")
        raw = bytes.fromhex(data)
        if len(raw) >= 32:
            command, _, _, error, invoke = struct.unpack_from("<HHIII", raw, 16)
            yield way, int(at), command, invoke, error, raw[32:]


def features(command, payload):
    """The features a request shows."""
    out = [COMMANDS[command]] if command in COMMANDS else []
    if command in (2, 3, 9) and len(payload) >= 4:
        out += [GROUPS[key]] if (key := (command, struct.unpack_from("<I", payload)[0])) in GROUPS else []
    if command == 6 and len(payload) >= 16:
        out += [MODES[mode]] if (mode := struct.unpack_from("<I", payload, 12)[0]) in MODES else []
    return out


def subscriptions(command, payload):
    """(mode, maximum delay, cycle time) of each subscription in a request."""
    if command == 6 and len(payload) >= 24:
        yield struct.unpack_from("<III", payload, 12)
    if command == 9 and len(payload) >= 16:
        group, items = struct.unpack_from("<II", payload)
        for i in range(items) if group == 0xF085 else ():
            yield struct.unpack_from("<III", payload, 16 + 40 * i + 12)


def samples(payload):
    """(handle, time stamp in units of 100 ns) of each sample in a notification."""
    at = 8
    for _ in range(struct.unpack_from("<I", payload, 4)[0]):
        stamp, count = struct.unpack_from("<QI", payload, at)
        at += 12
        for _ in range(count):
            handle, size = struct.unpack_from("<II", payload, at)
            yield handle, stamp
            at += 8 + size


def interval(times):
    """The median distance of times in ns, in ms; None with less than two different ones."""
    steps = [b - a for a, b in zip(times, times[1:])]
    return round(statistics.median(steps) / 1e6, 1) if steps else None


def read(log, client, server, seen, timing, intervals):
    """Adds what the log of a client against a server shows."""
    asked, cyclic = {}, {}
    for way, at, command, invoke, error, payload in packets(log):
        if way == ">":
            asked[invoke] = (command, features(command, payload))
            for name in asked[invoke][1]:
                seen.setdefault(name, set()).add("%s client" % client)
            for values in subscriptions(command, payload):
                timing.add((client, "sum" if command == 9 else "single", *values))
        elif command == 8:
            seen.setdefault(COMMANDS[8], set()).add("%s server" % server)
            seen[COMMANDS[8]].add("%s client" % client)
            for handle, stamp in samples(payload):
                if handle in cyclic:
                    cyclic[handle][0].append(stamp * 100)
                    cyclic[handle][1].append(at)
        elif error == 0 and payload[:4] == bytes(4) and asked.get(invoke, (0,))[0] == command:
            for name in asked[invoke][1]:
                seen.setdefault(name, set()).add("%s server" % server)
            if command == 6:
                cyclic.pop(handle := struct.unpack_from("<I", payload, 4)[0], None)
                if "notification.cyclic" in asked[invoke][1]:
                    cyclic[handle] = ([], [])
    for stamps, arrivals in cyclic.values():
        intervals.append((client, server, len(stamps), interval(stamps), interval(sorted(set(arrivals)))))


def record(net, caps, client, server, n):
    """The logs of a client's operations against a server."""
    ip, server_ip, relay = selftest.CLIENT_IP + n, selftest.SERVER_IP + n, "%s-relay-%d" % (selftest.RUN, n)
    # The relay has the address of the route, and the client another one: the server only sees the relay.
    selftest.start_server(net, server, server_ip, [ip])
    selftest.docker("run", "-d", "--name", relay, "--read-only", "--network", net.name, "--ip", net.prefix + str(ip), "--entrypoint", "python3",
                    selftest.image(PYTHON), "-u", "-c", RELAY, net.prefix + str(server_ip))
    peer = selftest.Client(net, "%s-wire-%d" % (selftest.RUN, n), client, ip + 100)
    by_address = client in BY_ADDRESS
    int1 = selftest.BASELINE.symbols["Main.int1"]
    symbols = ["Main.int1"] + (["%d/%d:INT" % (int1["indexGroup"], int1["indexOffset"])] if by_address else [])
    timed = ["--cycle-ms", str(CYCLE_MS), "--max-delay-ms", str(0 if by_address else DELAY_MS), "--count"]
    runs = [(op, selftest.arguments(args)) for rid, op, args, _ in selftest.table("cases.tsv", 4)
            if op not in ("identify", "add-route", "subscribe") and not rid.startswith("error.")]
    # One value of each kind is enough: what differs in a request is the command and the group.
    runs = [r for i, r in enumerate(runs) if r[0] not in [q[0] for q in runs[:i]]]
    runs += [("subscribe", ["--symbol", symbol, "--mode", mode, *timed, count]) for symbol in symbols for mode, count in (("on-change", "1"), ("cyclic", str(SAMPLES)))]
    for operation, args in runs:
        if operation in caps[client]["clientOperations"] and (operation in caps[server]["serverOperations"] or operation in ("subscribe", "sum-notify")):
            try:
                peer.run(ip, operation, [*args, "--timeout-ms", "3000"], local=ip, timeout=30)
            except subprocess.TimeoutExpired:
                pass
    peer.stop()
    return client, server, selftest.docker("logs", relay).stdout


def main(adapters):
    if not adapters:
        print(__doc__, file=sys.stderr)
        return 2
    caps = {a: selftest.capabilities(a) for a in adapters}
    pairs = [(c, s) for c in adapters if caps[c]["roles"]["client"] for s in adapters if caps[s]["roles"]["server"]]
    seen, timing, intervals = {}, set(), []
    with selftest.Network(selftest.RUN) as net, concurrent.futures.ThreadPoolExecutor(min(8, os.cpu_count() or 4)) as pool:
        for job in [pool.submit(record, net, caps, c, s, n) for n, (c, s) in enumerate(pairs)]:
            client, server, log = job.result()
            read(log, client, server, seen, timing, intervals)
    keys = ("client", "request", "mode", "maxDelay", "cycleTime")
    doc = {"schemaVersion": "1.0", "asked": {"cycleMs": CYCLE_MS, "maxDelayMs": DELAY_MS},
           "timing": [dict(zip(keys, t)) for t in sorted(timing) if t[3] or t[1] == "sum" or t[0] in BY_ADDRESS],
           "intervals": [dict(zip(("client", "server", "samples", "byTimeStampMs", "byArrivalMs"), i)) for i in sorted(intervals, key=lambda i: i[:2])],
           "features": {f: sorted(who) for f, who in sorted(seen.items())}}
    (selftest.ROOT / "docs/functionality/wire.json").write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    for t in doc["timing"]:
        print("%(client)-16s %(request)-7s mode %(mode)d  maximum delay %(maxDelay)-8d cycle time %(cycleTime)d" % t)
    for i in doc["intervals"]:
        print("%(client)-16s %(server)-16s %(samples)3d samples, apart by time stamp %(byTimeStampMs)s ms, by arrival %(byArrivalMs)s ms" % i)
    print("wire: %d features seen" % len(seen))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
