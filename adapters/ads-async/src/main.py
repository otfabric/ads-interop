# SPDX-License-Identifier: MIT
"""ads-interop adapter for ads-async: the server of docs/CONTAINER_CONTRACT.md,
and the client for the two operations on UDP.

The package answers every request itself. The adapter gives it the symbols of
the fixture, through the Database class it has for that.
"""

import asyncio
import ctypes
import functools
import importlib.metadata
import ipaddress
import json
import os
import re
import signal
import sys
from pathlib import Path

from ads_async import log, protocol, symbols
from ads_async.asyncio.server import AsyncioServer
from ads_async.bin.info import get_plc_info
from ads_async.bin.route import add_route_to_plc
from ads_async.constants import AdsDataType, AdsIndexGroup

ADAPTER = "ads-async"
READY = Path("/run/ads-interop/ready")
# The operations of the contract, and those the server has an answer for. It has
# no symbol list, no write by address and sends no notifications. Its answer
# to device-info has a second result field, so no client reads it right.
OPERATIONS = ["device-info", "state", "read", "write", "read-raw", "write-raw", "read-value", "symbols", "notify",
              "sum-read", "sum-write", "sum-read-write", "identify", "add-route", "call"]
CLIENT_OPERATIONS = ["identify", "add-route"]
SERVER_OPERATIONS = ["state", "read", "write", "read-raw", "sum-read"]
PRIMITIVES = {
    "BOOL": (ctypes.c_bool, AdsDataType.BIT), "BYTE": (ctypes.c_uint8, AdsDataType.UINT8),
    "SINT": (ctypes.c_int8, AdsDataType.INT8), "INT": (ctypes.c_int16, AdsDataType.INT16),
    "UINT": (ctypes.c_uint16, AdsDataType.UINT16), "DINT": (ctypes.c_int32, AdsDataType.INT32),
    "UDINT": (ctypes.c_uint32, AdsDataType.UINT32), "LINT": (ctypes.c_int64, AdsDataType.INT64),
    "REAL": (ctypes.c_float, AdsDataType.REAL32), "LREAL": (ctypes.c_double, AdsDataType.REAL64),
}
INDEX_GROUP = AdsIndexGroup.PLC_MEMORY_AREA  # 0x4020, the group of the contract's fixtures


class Usage(Exception):
    """An invocation the contract refuses (exit 2)."""


class Types:
    """The types of a fixture as ctypes, which lay out a structure as TwinCAT 3 does."""

    def __init__(self, declared):
        self.declared = {t["name"]: t for t in declared}

    @functools.cache
    def ctype(self, name):
        if name in PRIMITIVES:
            return PRIMITIVES[name][0]
        if m := re.fullmatch(r"(W?)STRING\((\d+)\)", name):
            return (ctypes.c_uint16 if m[1] else ctypes.c_uint8) * (int(m[2]) + 1)
        if m := re.fullmatch(r"ARRAY \[(-?\d+)\.\.(-?\d+)\] OF (.+)", name):
            return self.ctype(m[3]) * (int(m[2]) - int(m[1]) + 1)
        t = self.declared[name]
        if t["kind"] != "struct":
            return self.ctype(t["base"])
        fields = [(m["name"], self.ctype(m["type"])) for m in t["members"]]
        return type(name, (ctypes.LittleEndianStructure,), {"_fields_": fields})

    def parts(self, name, value):
        """(suffix, offset, type, value) of the type itself, its members and its elements."""
        yield "", 0, name, value
        if m := re.fullmatch(r"ARRAY \[(-?\d+)\.\.(-?\d+)\] OF (.+)", name):
            size = ctypes.sizeof(self.ctype(m[3]))
            inner = [("[%d]" % (int(m[1]) + i), i * size, m[3], v) for i, v in enumerate(value)]
        elif self.declared.get(name, {}).get("kind") == "struct":
            layout = self.ctype(name)
            inner = [("." + m["name"], getattr(layout, m["name"]).offset, m["type"], value[m["name"]])
                     for m in self.declared[name]["members"]]
        elif name in self.declared:
            yield from list(self.parts(self.declared[name]["base"], value))[1:]
            return
        else:
            return
        for suffix, offset, typ, v in inner:
            for s, o, t, w in self.parts(typ, v):
                yield suffix + s, offset + o, t, w

    def base(self, name):
        while name in self.declared and self.declared[name]["kind"] != "struct":
            name = self.declared[name]["base"]
        return name

    def leaf(self, name, value):
        """The bytes of a value that has no parts, or None."""
        name = self.base(name)
        if name in PRIMITIVES:
            return bytes(PRIMITIVES[name][0](value))
        if m := re.fullmatch(r"(W?)STRING\((\d+)\)", name):
            raw = value.encode("utf-16-le" if m[1] else "latin-1")
            if len(raw) >= ctypes.sizeof(self.ctype(name)):
                raise ValueError("%r does not fit %s" % (value, name))
            return raw
        return None


class FixtureDatabase(symbols.Database):
    """The symbols one after the other from offset 0, and their members and elements."""

    def __init__(self, doc):
        super().__init__()
        types = Types(doc["types"])
        size = sum(ctypes.sizeof(types.ctype(s["type"])) for s in doc["symbols"])
        area = symbols.DataArea(INDEX_GROUP, "fixture", memory_size=size)
        self.data_areas = [area]
        self.index_groups = {INDEX_GROUP: area}
        start = 0
        for s in doc["symbols"]:
            for suffix, offset, typ, value in types.parts(s["type"], s["value"]):
                raw = types.leaf(typ, value)
                if raw is not None:
                    area.memory.write(start + offset, raw)
                data_type, length = AdsDataType.UINT8, ctypes.sizeof(types.ctype(typ))
                if types.base(typ) in PRIMITIVES:
                    data_type, length = PRIMITIVES[types.base(typ)][1], 1
                name = s["name"] + suffix
                area.symbols[name.lower()] = symbols.BasicSymbol(
                    name=name, offset=start + offset, data_type=data_type, array_length=length, data_area=area, type_name=typ)
            start += ctypes.sizeof(types.ctype(s["type"]))

    def get_symbol_by_name(self, symbol_name):
        return self.index_groups[INDEX_GROUP].symbols[symbol_name.lower()]  # TwinCAT ignores the case


class Device(protocol.Server):
    """The package's server with the version of the fixture; it has no parameter for it."""

    def __init__(self, database, doc):
        super().__init__(database, net_id=doc["netId"], name=doc["deviceName"])
        v = doc["deviceVersion"]
        self._version = (v["major"], v["minor"], v["build"])


async def serve(doc, port, emit):
    stop = asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(s, stop.set)
    database = FixtureDatabase(doc)
    server = AsyncioServer(database, port=port, net_id=doc["netId"], hosts=["0.0.0.0"])
    server.server = Device(database, doc)
    await server.start()
    READY.touch()
    emit({"event": "ready", "adapter": ADAPTER, "fixture": doc["name"], "netId": doc["netId"], "adsPort": doc["adsPort"], "port": port})
    await stop.wait()
    READY.unlink()
    await server.stop()
    emit({"event": "stopped"})


def server(args, emit):
    if len(args) % 2:
        raise Usage("%s needs a value" % args[-1])
    name, port = "baseline", 48898
    for flag, value in zip(args[::2], args[1::2]):
        if flag == "--fixture":
            name = value
        elif flag == "--port":
            if not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= 65535:
                raise Usage("--port: %s is not a port" % value)
            port = int(value)
        elif flag == "--route":
            # The package has no routes: it answers every client. The flag is only checked.
            client_id, _, ip = value.partition("=")
            net_id("--route %s" % value, client_id)
            try:
                ipaddress.IPv4Address(ip)
            except ValueError:
                raise Usage("--route %s is not NETID=IP" % value) from None
        else:
            raise Usage("unknown flag %s" % flag)
    try:
        doc = json.loads(fixture_path(name).read_text())
        FixtureDatabase(doc)
        if doc["adsState"] != 5 or doc["deviceState"] != 0:
            raise ValueError("the package is always in the ADS state 5 (run) and the device state 0")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Usage("invalid fixture: %s" % e) from None
    log.configure(file=sys.stderr)
    asyncio.run(serve(doc, port, emit))
    return 0


def net_id(flag, value):
    parts = value.split(".")
    if len(parts) != 6 or not all(re.fullmatch(r"[0-9]{1,3}", p) and int(p) < 256 for p in parts):
        raise Usage("%s is not an AMS NetID" % flag)
    return value


def number(flag, value, low, high):
    if not re.fullmatch(r"[0-9]{1,10}", value) or not low <= int(value) <= high:
        raise Usage("%s is not a number from %d to %d" % (flag, low, high))
    return int(value)


def client(operation, args):
    """(result, None) or (None, (exit code, error code, ADS error, message))"""
    if len(args) % 2:
        raise Usage("%s needs a value" % args[-1])
    values = dict(zip(args[::2], args[1::2]))
    required = ["--host", "--target-netid", "--target-port", "--local-netid"]
    if operation == "add-route":
        required += ["--route-name", "--route-address", "--username", "--password"]
    for flag in values:
        if flag not in required + ["--port", "--timeout-ms"]:
            raise Usage("unknown flag %s" % flag)
    for flag in required:
        if flag not in values:
            raise Usage("%s is required" % flag)
    net_id("--target-netid", values["--target-netid"])
    local = net_id("--local-netid", values["--local-netid"])
    number("--target-port", values["--target-port"], 1, 65535)
    number("--port", values.get("--port", "48898"), 1, 65535)
    timeout = number("--timeout-ms", values.get("--timeout-ms", "5000"), 1, 600000) / 1000
    log.configure(file=sys.stderr)
    try:
        if operation == "identify":
            answer = next(get_plc_info(values["--host"], timeout=timeout), None)
        else:  # the limit of 2 s is the package's
            answer = add_route_to_plc(values["--host"], source_net_id=local, source_name=values["--route-address"],
                                      username=values["--username"], password=values["--password"], route_name=values["--route-name"])
    except Exception as e:  # what the package raises for an answer it cannot read
        return None, (5, "protocol-error", None, "%s: %s" % (type(e).__name__, e))
    if answer is None:
        return None, (4, "timeout", None, "no answer")
    if operation == "identify":
        return {"netId": answer["source_net_id"], "name": answer["plc_name"], "version": None}, None
    if answer["authentication_error"]:  # what the package calls the status 0x704
        return None, (1, "ads-error", 0x704, "authentication error")
    return {}, None


def fixture_path(name):
    if not re.fullmatch(r"[a-z0-9-]+", name):
        raise Usage("no such fixture")
    return Path("/fixtures", name, "fixture.json")


def main(args):
    out = sys.stdout
    sys.stdout = sys.stderr  # the package prints; stdout carries documents only

    def emit(doc):
        print(json.dumps(doc, separators=(",", ":")), file=out, flush=True)

    version, upstream = os.environ.get("ADAPTER_VERSION", "dev"), importlib.metadata.version("ads-async")
    command, rest = args[0] if args else "server", args[1:]
    if command == "server":
        return server(rest, emit)
    if command == "client":
        if not rest or rest[0] not in OPERATIONS:
            raise Usage("unknown operation")
        result, error = None, (3, "unsupported", None, "this adapter has the client of ads-async for UDP only")
        if rest[0] in CLIENT_OPERATIONS:
            result, error = client(rest[0], rest[1:])
        emit({"schemaVersion": "1.0", "adapter": ADAPTER, "operation": rest[0], "ok": error is None, "result": result,
              "error": error and {"code": error[1], "adsError": error[2], "message": error[3]}})
        return error[0] if error else 0
    if command == "print-capabilities":
        emit({"schemaVersion": "1.0", "adapter": ADAPTER, "adapterVersion": version, "protocol": "ads",
              "upstream": {"name": "ads-async", "version": upstream, "license": "BSD-3-Clause (SLAC variant)", "independentEngine": True},
              "roles": {"server": True, "client": True}, "clientOperations": CLIENT_OPERATIONS, "serverOperations": SERVER_OPERATIONS})
        return 0
    if command == "print-fixture":
        try:
            out.write(fixture_path(rest[0] if rest else "baseline").read_text())
        except (OSError, Usage):
            print("no such fixture", file=sys.stderr)
            return 1
        return 0
    if command == "version":
        print("%s %s (ads-async %s)" % (ADAPTER, version, upstream), file=out)
        return 0
    raise Usage("unknown command %s" % command)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Usage as e:
        print("usage: %s" % e, file=sys.stderr)
        sys.exit(2)
