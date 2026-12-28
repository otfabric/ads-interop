# SPDX-License-Identifier: MIT
"""ads-interop adapter for ads-async: the server and the client of
docs/CONTAINER_CONTRACT.md.

The package answers every request itself. The adapter gives it the symbols of
the fixture, through the Database class it has for that. The client uses the
functions of the package, and its request structures where it has no function.
compat.py makes it work with the Python of the image.
"""

import asyncio
import ctypes
import functools
import importlib.metadata
import ipaddress
import itertools
import json
import os
import re
import signal
import sys
from pathlib import Path

from ads_async import exceptions, log, protocol, structs, symbols
from ads_async.asyncio.client import Client
from ads_async.asyncio.server import AsyncioServer
from ads_async.bin.info import get_plc_info
from ads_async.bin.route import add_route_to_plc
from ads_async.constants import AdsDataType, AdsIndexGroup, AdsTransmissionMode

import compat

ADAPTER = "ads-async"
READY = Path("/run/ads-interop/ready")
# The flags of each operation of the client, beside those of every operation.
# The package has no structure for a ReadState request, one for WriteControl
# that it cannot serialize, and only constants for the other operations.
CLIENT_OPERATIONS = {
    "device-info": [], "read": ["--symbol", "--length"], "write": ["--symbol", "--data"],
    "read-raw": ["--index-group", "--index-offset", "--length"], "write-raw": ["--index-group", "--index-offset", "--data"],
    "read-write": ["--index-group", "--index-offset", "--length", "--data"],
    "read-value": ["--symbol"], "write-value": ["--symbol", "--value"], "symbol-info": ["--symbol"],
    "notify": ["--symbol", "--data"],
    "subscribe": ["--symbol", "--mode", "--cycle-ms", "--max-delay-ms", "--count", "--writes"],
    "file-read": ["--path"], "log-messages": ["--count"], "identify": [],
    "add-route": ["--route-name", "--route-address", "--username", "--password"],
}
UNSUPPORTED = ["state", "symbols", "sum-read", "sum-write", "sum-read-write", "call", "write-control", "read-by-name", "types",
               "symbol-version", "sum-read-ex", "sum-read-ex2", "sum-handles", "sum-notify", "file-write", "file-delete", "file-list",
               "file-append", "file-rename", "system-state", "tool", "switch-route"]
# What the server has an answer for. It has no symbol list, no write by address
# and sends no notifications. Its answer to device-info has a second result
# field, so no client reads it right.
SERVER_OPERATIONS = ["state", "read", "write", "read-raw", "read-value", "symbol-info", "sum-read"]
FIXTURES = ["baseline", "types"]
PRIMITIVES = {
    "BOOL": (ctypes.c_bool, AdsDataType.BIT), "BYTE": (ctypes.c_uint8, AdsDataType.UINT8),
    "SINT": (ctypes.c_int8, AdsDataType.INT8), "INT": (ctypes.c_int16, AdsDataType.INT16),
    "UINT": (ctypes.c_uint16, AdsDataType.UINT16), "DINT": (ctypes.c_int32, AdsDataType.INT32),
    "UDINT": (ctypes.c_uint32, AdsDataType.UINT32), "LINT": (ctypes.c_int64, AdsDataType.INT64),
    "REAL": (ctypes.c_float, AdsDataType.REAL32), "LREAL": (ctypes.c_double, AdsDataType.REAL64),
    "WORD": (ctypes.c_uint16, AdsDataType.UINT16), "DWORD": (ctypes.c_uint32, AdsDataType.UINT32),
    "LWORD": (ctypes.c_uint64, AdsDataType.UINT64), "USINT": (ctypes.c_uint8, AdsDataType.UINT8),
    "ULINT": (ctypes.c_uint64, AdsDataType.UINT64),
    **{name: (ctypes.c_uint32, AdsDataType.UINT32) for name in ("TIME", "TIME_OF_DAY", "DATE", "DATE_AND_TIME")},
    **{name: (ctypes.c_uint64, AdsDataType.UINT64) for name in ("LTIME", "LTIME_OF_DAY", "LDATE", "LDATE_AND_TIME")},
}
INDEX_GROUP = AdsIndexGroup.PLC_MEMORY_AREA  # 0x4020, the group of the contract's fixtures


class Usage(Exception):
    """An invocation the contract refuses (exit 2)."""


def array(name):
    """(the indices of each element, the type of an element) of an array type, or None."""
    m = re.fullmatch(r"ARRAY \[([-0-9.,]+)\] OF (.+)", name)
    if not m:
        return None
    bounds = [tuple(map(int, d.split(".."))) for d in m[1].split(",")]
    return list(itertools.product(*(range(low, high + 1) for low, high in bounds))), m[2]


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
        if found := array(name):
            return self.ctype(found[1]) * len(found[0])
        t = self.declared[name]
        if t["kind"] != "struct":
            return self.ctype(t["base"])
        fields = [(m["name"], self.ctype(m["type"])) for m in t["members"]]
        return type(name, (ctypes.LittleEndianStructure,), {"_fields_": fields})

    def parts(self, name, value):
        """(suffix, offset, type, value) of the type itself, its members and its elements."""
        yield "", 0, name, value
        if found := array(name):
            indices, element = found
            size = ctypes.sizeof(self.ctype(element))
            for _ in indices[0][1:]:  # one list for all dimensions
                value = [v for row in value for v in row]
            inner = [("[%s]" % ",".join(map(str, index)), i * size, element, v)
                     for i, (index, v) in enumerate(zip(indices, value, strict=True))]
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

    def symbol(self, area, name, offset, typ):
        """The symbol as the package makes one from a .tmc file: elements of a basic type, or a ComplexSymbol."""
        common = {"name": name, "offset": offset, "data_area": area, "type_name": typ}
        base, count = self.base(typ), 1
        while found := array(base):
            base, count = self.base(found[1]), count * len(found[0])
        size = ctypes.sizeof(self.ctype(base))
        if base in PRIMITIVES:
            return symbols.BasicSymbol(data_type=PRIMITIVES[base][1], array_length=count, **common)
        if base in self.declared:
            return symbols.ComplexSymbol(struct_size=size, array_length=count, **common)
        # The package has no WSTRING in a .tmc file, and 4 bytes for a character of one on Linux: as bytes here.
        data_type = AdsDataType.UINT8 if base.startswith("W") else AdsDataType.STRING
        return symbols.BasicSymbol(data_type=data_type, array_length=count * size, **common)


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
                name = s["name"] + suffix
                area.symbols[name.lower()] = types.symbol(area, name, start + offset, typ)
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
    return ".".join(str(int(p)) for p in parts)


def number(low, high):
    def parse(flag, value):
        if not re.fullmatch(r"[0-9]{1,10}", value) or not low <= int(value) <= high:
            raise Usage("%s is not a number from %d to %d" % (flag, low, high))
        return int(value)
    return parse


def data(flag, value):
    if not re.fullmatch(r"([0-9a-fA-F]{2})+", value):
        raise Usage("%s is not hex" % flag)
    return bytes.fromhex(value)


def json_value(flag, value):
    try:
        return json.loads(value)
    except ValueError:
        raise Usage("%s is not JSON" % flag) from None


def mode(flag, value):
    modes = {"on-change": AdsTransmissionMode.SERVERONCHA, "cyclic": AdsTransmissionMode.SERVERCYCLE}
    if value not in modes:
        raise Usage("%s is not on-change or cyclic" % flag)
    return modes[value]


COMMON = ["--host", "--port", "--target-netid", "--target-port", "--local-netid", "--timeout-ms"]
DEFAULTS = {"--port": "48898", "--timeout-ms": "5000", "--writes": ""}
PARSERS = {
    "--port": number(1, 65535), "--target-port": number(1, 65535), "--timeout-ms": number(1, 600000),
    "--target-netid": net_id, "--local-netid": net_id, "--length": number(1, 1 << 20),
    "--index-group": number(0, 0xFFFFFFFF), "--index-offset": number(0, 0xFFFFFFFF),
    "--data": data, "--value": json_value, "--mode": mode, "--count": number(1, 10000),
    "--cycle-ms": number(0, 429496), "--max-delay-ms": number(0, 429496),
    "--writes": lambda flag, value: [data(flag, v) for v in value.split(",")] if value else [],
}


def flags(operation, args):
    """The values of the flags, without the dashes."""
    if len(args) % 2:
        raise Usage("%s needs a value" % args[-1])
    known, values = COMMON + CLIENT_OPERATIONS[operation], dict(zip(args[::2], args[1::2]))
    for flag in values:
        if flag not in known:
            raise Usage("unknown flag %s" % flag)
    for flag in known:
        if flag not in values and flag not in DEFAULTS:
            raise Usage("%s is required" % flag)
    f = {flag[2:]: PARSERS.get(flag, lambda _, v: v)(flag, values.get(flag, DEFAULTS.get(flag))) for flag in known}
    if operation == "subscribe" and len(f["writes"]) >= f["count"]:
        raise Usage("--count has no sample for each of --writes")
    return f


# ---- the client on TCP -------------------------------------------------------

class ConnectFailed(Exception):
    pass


async def device_info(circuit, f):
    i = await circuit.get_device_information()
    major, minor, build = i.version_tuple
    return {"name": i.name, "version": {"major": major, "minor": minor, "build": build}}


async def read(circuit, f):
    handle = await circuit.get_symbol_handle_by_name(f["symbol"])
    try:
        return {"data": (await circuit.get_value_by_handle(handle, f["length"])).data.hex()}
    finally:
        await circuit.release_handle(handle)


async def write_symbol(circuit, name, value):
    """The package has no function to write: its request, with a handle."""
    handle = await circuit.get_symbol_handle_by_name(name)
    try:
        await circuit.write_and_read(structs.AdsWriteRequest(AdsIndexGroup.SYM_VALBYHND, handle, value))
    finally:
        await circuit.release_handle(handle)
    return {}


async def write(circuit, f):
    return await write_symbol(circuit, f["symbol"], f["data"])


async def read_raw(circuit, f):
    request = structs.AdsReadRequest(f["index-group"], f["index-offset"], f["length"])
    return {"data": (await circuit.write_and_read(request)).data.hex()}


async def write_raw(circuit, f):
    await circuit.write_and_read(structs.AdsWriteRequest(f["index-group"], f["index-offset"], f["data"]))
    return {}


async def read_write(circuit, f):
    request = circuit.circuit.index_group_read_write_request(f["index-group"], f["index-offset"], f["data"], f["length"])
    return {"data": (await circuit.write_and_read(request)).data.hex()}


async def symbol_info(circuit, f):
    i = await circuit.get_symbol_info_by_name(f["symbol"])
    return {"name": i.name, "type": i.type_name, "size": i.size, "indexGroup": int(i.index_group), "indexOffset": i.index_offset}


async def read_value(circuit, f):
    symbol = circuit.get_symbol_by_name(f["symbol"])
    symbol.string_encoding = "latin-1"  # an option of the package, which has UTF-8 by default
    value = await symbol.read()
    if isinstance(value, tuple):  # which the package gives for one number too
        value = value[0] if len(value) == 1 and not array(symbol.info.type_name) else list(value)
    return {"value": value}


async def write_value(circuit, f):
    info = await circuit.get_symbol_info_by_name(f["symbol"])
    count = info.size // ctypes.sizeof(info.data_type.ctypes_type)
    _, value = structs.serialize_data(info.data_type, f["value"], count)
    return await write_symbol(circuit, f["symbol"], value)


async def subscribe(circuit, f):
    """The samples as (time stamp, bytes)."""
    limit, arrived, samples = f["timeout-ms"] / 1000, asyncio.Queue(), []

    async def got(sub, header, timestamp, sample):  # the package keeps a weak reference only
        await arrived.put((timestamp, sample.data))

    symbol = circuit.get_symbol_by_name(f["symbol"])
    await symbol.initialize()
    # By the handle: Symbol.add_notification() has the address, which the server of beckhoff-dotnet refuses.
    # Both times are milliseconds, as the package documents them. It sends the numbers as they are.
    notification = circuit.add_notification_by_index(AdsIndexGroup.SYM_VALBYHND, symbol.handle, length=symbol.info.size, mode=f["mode"],
                                                     max_delay=f["max-delay-ms"], cycle_time=f["cycle-ms"])
    notification.add_callback(got)  # sends the request; the package only logs a refusal
    samples.append(await asyncio.wait_for(arrived.get(), limit))
    for value in f["writes"]:
        await circuit.write_and_read(structs.AdsWriteRequest(AdsIndexGroup.SYM_VALBYHND, symbol.handle, value))
        samples.append(await asyncio.wait_for(arrived.get(), limit))
    while len(samples) < f["count"]:
        samples.append(await asyncio.wait_for(arrived.get(), limit))
    # Notification.clear() does not send it.
    await circuit.write_and_read(circuit.circuit.remove_notification(notification.handle))
    return samples


async def subscribe_samples(circuit, f):
    return {"samples": [{"data": sample.hex(), "timestamp": timestamp.isoformat(timespec="microseconds") + "Z"}
                        for timestamp, sample in await subscribe(circuit, f)]}


async def notify(circuit, f):
    f = {**f, "mode": AdsTransmissionMode.SERVERONCHA, "cycle-ms": 50, "max-delay-ms": 0, "count": 2, "writes": [f["data"]]}
    return {"samples": [sample.hex() for _, sample in await subscribe(circuit, f)]}


async def log_messages(circuit, f):
    """The messages of the logger, at the port that the package has for it."""
    arrived, messages = asyncio.Queue(), []

    async def got(sub, header, timestamp, sample):  # the package keeps a weak reference only
        await arrived.put(sample.as_log_message())

    notification = circuit.enable_log_system(length=1024)
    notification.add_callback(got)
    while len(messages) < f["count"]:
        m = await asyncio.wait_for(arrived.get(), f["timeout-ms"] / 1000)
        messages.append({"timestamp": m.timestamp.isoformat(timespec="microseconds") + "Z", "port": m.ams_port,
                         "sender": m.sender_name.decode("latin-1"), "text": m.message.split(b"\0")[0].decode("latin-1")})
    await circuit.write_and_read(circuit.circuit.remove_notification(notification.handle))
    return {"messages": messages}


async def file_read(circuit, f):
    return {"data": (await circuit.get_file(f["path"])).hex()}


TCP = {"device-info": device_info, "read": read, "write": write, "read-raw": read_raw, "write-raw": write_raw,
       "read-write": read_write, "read-value": read_value, "write-value": write_value, "symbol-info": symbol_info,
       "notify": notify, "subscribe": subscribe_samples, "file-read": file_read, "log-messages": log_messages}


async def tcp(operation, f):
    """--timeout-ms is the limit of the connection and of each notification. That of an answer is the package's: 2 s."""
    client = Client((f["host"], f["port"]), our_net_id=f["local-netid"], reconnect_rate=None)
    connected = asyncio.create_task(client.wait_for_connection())  # which waits for ever after a refusal
    failed = asyncio.create_task(client._disconnect_event.wait())
    done, _ = await asyncio.wait({connected, failed}, timeout=f["timeout-ms"] / 1000, return_when=asyncio.FIRST_COMPLETED)
    if failed in done:
        raise ConnectFailed("no connection to %s:%d" % (f["host"], f["port"]))
    if not done:
        raise TimeoutError("no connection in time")
    circuit = client.get_circuit(f["target-netid"])
    circuit.default_port = f["target-port"]
    try:
        return await TCP[operation](circuit, f)
    finally:
        await client.close()


# ---- the client on UDP -------------------------------------------------------

def identify(f):
    answer = next(get_plc_info(f["host"], timeout=f["timeout-ms"] / 1000), None)
    if answer is None:
        raise TimeoutError("no answer")
    return {"netId": answer["source_net_id"], "name": answer["plc_name"], "version": None}


def add_route(f):
    answer = add_route_to_plc(f["host"], source_net_id=f["local-netid"], source_name=f["route-address"],
                              username=f["username"], password=f["password"], route_name=f["route-name"])
    if answer is None:  # after 2 s, the limit of the package
        raise TimeoutError("no answer")
    if answer["authentication_error"]:  # what the package calls the status 0x704
        raise exceptions.RequestFailedError("authentication error", code=0x704, request=None)
    return {}


def client(operation, args):
    """(result, None) or (None, (exit code, error code, ADS error, message))"""
    f = flags(operation, args)
    log.configure(file=sys.stderr)
    if operation in TCP:
        compat.apply()
    try:
        if operation in TCP:
            result = asyncio.run(tcp(operation, f))
        else:
            result = identify(f) if operation == "identify" else add_route(f)
        json.dumps(result)
        return result, None
    except exceptions.RequestFailedError as e:
        return None, (1, "ads-error", int(e.code), str(e))
    except TimeoutError as e:
        return None, (4, "timeout", None, str(e) or "no notification in time")
    except ConnectFailed as e:
        return None, (6, "connect-failed", None, str(e))
    except Exception as e:  # what the package raises for an answer or a value it cannot handle
        return None, (5, "protocol-error", None, "%s: %s" % (type(e).__name__, e))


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
        if not rest or rest[0] not in [*CLIENT_OPERATIONS, *UNSUPPORTED]:
            raise Usage("unknown operation")
        result, error = None, (3, "unsupported", None, "ads-async has no function for it")
        if rest[0] in CLIENT_OPERATIONS:
            result, error = client(rest[0], rest[1:])
        emit({"schemaVersion": "1.0", "adapter": ADAPTER, "operation": rest[0], "ok": error is None, "result": result,
              "error": error and {"code": error[1], "adsError": error[2], "message": error[3]}})
        return error[0] if error else 0
    if command == "print-capabilities":
        emit({"schemaVersion": "1.0", "adapter": ADAPTER, "adapterVersion": version, "protocol": "ads",
              "upstream": {"name": "ads-async", "version": upstream, "license": "BSD-3-Clause (SLAC variant)", "independentEngine": True},
              "roles": {"server": True, "client": True}, "clientOperations": list(CLIENT_OPERATIONS), "serverOperations": SERVER_OPERATIONS, "fixtures": FIXTURES})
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
