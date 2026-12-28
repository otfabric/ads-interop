# SPDX-License-Identifier: MIT
"""ads-interop adapter for pyads: the server and the client of
docs/CONTAINER_CONTRACT.md.

The client of pyads calls Beckhoff's AdsLib, which is in its wheel, so its
requests are those of the adslib adapter. The operations on UDP, the packing of
the sum commands and the conversion of values are its own Python code, and so
is the server: its AdsTestServer with the AdvancedHandler, as they are. The
adapter gives that server the symbols of the fixture.
"""

import ctypes
import importlib.metadata
import ipaddress
import json
import os
import queue
import re
import signal
import socket
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pyads
from pyads import constants, pyads_ex
from pyads.errorcodes import ERROR_CODES
from pyads.testserver import AdsTestServer, AdvancedHandler, PLCVariable

ADAPTER = "pyads"
READY = Path("/run/ads-interop/ready")
# The flags of each operation of the client, beside those of every operation.
CLIENT_OPERATIONS = {
    "device-info": [], "state": [], "read": ["--symbol", "--length"], "write": ["--symbol", "--data"],
    "read-raw": ["--index-group", "--index-offset", "--length"], "write-raw": ["--index-group", "--index-offset", "--data"],
    "read-write": ["--index-group", "--index-offset", "--length", "--data"],
    "write-control": ["--ads-state", "--device-state", "--data"],
    "read-value": ["--symbol"], "write-value": ["--symbol", "--value"], "symbols": [], "symbol-info": ["--symbol"],
    "symbol-version": [],
    "notify": ["--symbol", "--data"],
    "subscribe": ["--symbol", "--mode", "--cycle-ms", "--max-delay-ms", "--count", "--writes"],
    "sum-read": ["--items"], "sum-write": ["--items"], "identify": [],
    "add-route": ["--route-name", "--route-address", "--username", "--password"],
}
UNSUPPORTED = ["sum-read-write", "call", "read-by-name", "types", "sum-read-ex", "sum-read-ex2", "sum-handles", "sum-notify",
               "file-read", "file-write", "file-delete", "file-list", "file-append", "file-rename", "system-state",
               "tool", "log-messages", "switch-route"]
# What the server has an answer for. Its name and version are its own, its
# symbol list has no names, and it sends no notifications. It accepts
# write-control without effect.
SERVER_OPERATIONS = ["state", "read", "write", "read-raw", "write-raw", "symbol-info", "sum-read", "sum-write", "write-control"]
FIXTURES = ["baseline", "types"]
INDEX_GROUP = constants.INDEXGROUP_MEMORYBYTE  # 0x4020, the group of the contract's fixtures
PRIMITIVES = {
    "BOOL": (ctypes.c_bool, constants.ADST_BIT),
    "REAL": (ctypes.c_float, constants.ADST_REAL32), "LREAL": (ctypes.c_double, constants.ADST_REAL64),
    "SINT": (ctypes.c_int8, constants.ADST_INT8), "INT": (ctypes.c_int16, constants.ADST_INT16),
    "DINT": (ctypes.c_int32, constants.ADST_INT32), "LINT": (ctypes.c_int64, constants.ADST_INT64),
    **{name: (ctypes.c_uint8, constants.ADST_UINT8) for name in ("BYTE", "USINT")},
    **{name: (ctypes.c_uint16, constants.ADST_UINT16) for name in ("WORD", "UINT")},
    **{name: (ctypes.c_uint32, constants.ADST_UINT32)
       for name in ("DWORD", "UDINT", "TIME", "TIME_OF_DAY", "DATE", "DATE_AND_TIME")},
    **{name: (ctypes.c_uint64, constants.ADST_UINT64)
       for name in ("LWORD", "ULINT", "LTIME", "LTIME_OF_DAY", "LDATE", "LDATE_AND_TIME")},
}


class Usage(Exception):
    """An invocation the contract refuses (exit 2)."""


# ---- the server --------------------------------------------------------------

class Types:
    """The types of a fixture: their bytes, and the data type that ADS has for them."""

    def __init__(self, declared):
        self.declared = {t["name"]: t for t in declared}

    def encode(self, name, value):
        """(bytes, alignment, ADST_*)"""
        if name in PRIMITIVES:
            ctype, data_type = PRIMITIVES[name]
            return bytes(ctype(value)), ctypes.sizeof(ctype), data_type
        if m := re.fullmatch(r"(W?)STRING\((\d+)\)", name):
            unit = 2 if m[1] else 1
            raw = value.encode("utf-16-le" if m[1] else "latin-1")
            if len(raw) > unit * int(m[2]):
                raise ValueError("%r does not fit %s" % (value, name))
            return raw.ljust(unit * (int(m[2]) + 1), b"\0"), unit, constants.ADST_WSTRING if m[1] else constants.ADST_STRING
        if m := re.fullmatch(r"ARRAY \[(-?\d+)\.\.(-?\d+)((?:,[-0-9.]+)?)\] OF (.+)", name):
            if len(value) != int(m[2]) - int(m[1]) + 1:
                raise ValueError("%s has %d elements" % (name, len(value)))
            element = "ARRAY [%s] OF %s" % (m[3][1:], m[4]) if m[3] else m[4]
            parts = [self.encode(element, v) for v in value]
            return b"".join(p[0] for p in parts), *parts[0][1:]
        t = self.declared[name]
        if t["kind"] != "struct":
            return self.encode(t["base"], value)
        out, align = b"", 1
        for member in t["members"]:
            raw, a, _ = self.encode(member["type"], value[member["name"]])
            out, align = out.ljust(-(-len(out) // a) * a, b"\0") + raw, max(align, a)
        return out.ljust(-(-len(out) // align) * align, b"\0"), align, constants.ADST_BIGTYPE


def handler(doc):
    """The symbols one after the other from offset 0. The handler keeps a value
    for each address and has no link between values, so there are no members
    and elements."""
    out, types, offset = AdvancedHandler(), Types(doc["types"]), 0
    for s in doc["symbols"]:
        raw, _, data_type = types.encode(s["type"], s["value"])
        out.add_variable(PLCVariable(s["name"], raw, data_type, s["type"], index_group=INDEX_GROUP, index_offset=offset))
        offset += len(raw)
    return out


def serve(doc, port, emit):
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    device = AdsTestServer(handler(doc), ip_address="0.0.0.0", port=port, logging=False)
    device.start()
    while not device.server.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN):  # its thread listens
        time.sleep(0.01)
    READY.touch()
    emit({"event": "ready", "adapter": ADAPTER, "fixture": doc["name"], "netId": doc["netId"], "adsPort": doc["adsPort"], "port": port})
    stop.wait()
    READY.unlink()
    device.stop()
    emit({"event": "stopped"})


def server(args, emit):
    if len(args) % 2:
        raise Usage("%s needs a value" % args[-1])
    name, port = "baseline", 48898
    for flag, value in zip(args[::2], args[1::2]):
        if flag == "--fixture":
            name = value
        elif flag == "--port":
            port = number(1, 65535)(flag, value)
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
        handler(doc)
        if doc["adsState"] != 5 or doc["deviceState"] != 0:
            raise ValueError("the package is always in the ADS state 5 (run) and the device state 0")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Usage("invalid fixture: %s" % e) from None
    serve(doc, port, emit)
    return 0


# ---- flags -------------------------------------------------------------------

def net_id(flag, value):
    parts = value.split(".")
    if len(parts) != 6 or not all(re.fullmatch(r"[0-9]{1,3}", p) and int(p) < 256 for p in parts):
        raise Usage("%s is not an AMS NetID" % flag)
    return value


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
    modes = {"on-change": pyads.ADSTRANS_SERVERONCHA, "cyclic": pyads.ADSTRANS_SERVERCYCLE}
    if value not in modes:
        raise Usage("%s is not on-change or cyclic" % flag)
    return modes[value]


U32 = number(0, 0xFFFFFFFF)
COMMON = ["--host", "--port", "--target-netid", "--target-port", "--local-netid", "--timeout-ms"]
DEFAULTS = {"--port": "48898", "--timeout-ms": "5000", "--writes": ""}
PARSERS = {
    "--port": number(1, 65535), "--target-port": number(1, 65535), "--timeout-ms": number(1, 600000),
    "--target-netid": net_id, "--local-netid": net_id, "--length": number(1, 1 << 20), "--index-group": U32, "--index-offset": U32,
    "--ads-state": number(0, 65535), "--device-state": number(0, 65535),
    "--data": data, "--value": json_value, "--mode": mode, "--count": number(1, 10000),
    "--cycle-ms": number(0, 429496), "--max-delay-ms": number(0, 429496),
    "--writes": lambda flag, value: [data(flag, v) for v in value.split(",")] if value else [],
}


def item(operation, text):
    """(index group, index offset, length or data) of an item of a sum command"""
    parts = text.split(":")
    if len(parts) != 3:
        raise Usage("--items %s has not three parts" % text)
    last = number(1, 1 << 20) if operation == "sum-read" else data
    return U32("--items", parts[0]), U32("--items", parts[1]), last("--items", parts[2])


def flags(operation, args):
    """The values of the flags, without the dashes."""
    if len(args) % 2:
        raise Usage("%s needs a value" % args[-1])
    known, values = COMMON + CLIENT_OPERATIONS[operation], dict(zip(args[::2], args[1::2]))
    for flag in values:
        if flag not in known:
            raise Usage("unknown flag %s" % flag)
    optional = [*DEFAULTS, *(["--data"] if operation == "write-control" else [])]
    for flag in known:
        if flag not in values and flag not in optional:
            raise Usage("%s is required" % flag)
    f = {flag[2:]: PARSERS.get(flag, lambda _, v: v)(flag, values.get(flag, DEFAULTS.get(flag)))
         for flag in known if flag in values or flag in DEFAULTS}
    if operation in ("sum-read", "sum-write"):
        f["items"] = [item(operation, i) for i in f["items"].split(",")]
    if operation == "subscribe" and len(f["writes"]) >= f["count"]:
        raise Usage("--count has no sample for each of --writes")
    return f


# ---- the client on TCP -------------------------------------------------------

def plc_bytes(length):
    """The PLC type of a value that is bytes."""
    return ctypes.c_ubyte * length


def device_info(plc, f):
    name, v = plc.read_device_info()
    return {"name": name, "version": {"major": v.version, "minor": v.revision, "build": v.build}}


def state(plc, f):
    ads, device = plc.read_state()
    return {"adsState": ads, "deviceState": device}


def write_control(plc, f):
    value = f.get("data", b"")
    plc.write_control(f["ads-state"], f["device-state"], value, lambda v: plc_bytes(len(v))(*v))
    return {}


# pyads does not tell the length of an answer: a short one is an error of it.
def read(plc, f):
    return {"data": bytes(plc.read_by_name(f["symbol"], plc_bytes(f["length"]), return_ctypes=True)).hex()}


def read_raw(plc, f):
    return {"data": bytes(plc.read(f["index-group"], f["index-offset"], plc_bytes(f["length"]), return_ctypes=True)).hex()}


def read_write(plc, f):
    value = plc.read_write(f["index-group"], f["index-offset"], plc_bytes(f["length"]), f["data"], plc_bytes(len(f["data"])),
                           return_ctypes=True)
    return {"data": bytes(value).hex()}


def write_bytes(plc, name, value):
    plc.write_by_name(name, value, plc_bytes(len(value)))
    return {}


def write(plc, f):
    return write_bytes(plc, f["symbol"], f["data"])


def write_raw(plc, f):
    plc.write(f["index-group"], f["index-offset"], f["data"], plc_bytes(len(f["data"])))
    return {}


def info(plc, name):
    return pyads_ex.adsGetSymbolInfo(plc._port, plc._adr, name)


def symbol_info(plc, f):
    i = info(plc, f["symbol"])
    return {"name": i.name, "type": i.symbol_type, "size": i.size, "indexGroup": i.iGroup, "indexOffset": i.iOffs}


def symbols(plc, f):
    return {"symbols": [{"name": s.name, "type": s.symbol_type, "size": None, "indexGroup": s.index_group, "indexOffset": s.index_offset}
                        for s in plc.get_all_symbols()]}


def symbol_version(plc, f):
    """pyads has the index group and the type, and no function."""
    return {"version": plc.read(constants.ADSIGRP_SYM_VERSION, 0, pyads.PLCTYPE_USINT)}


def item_result(result):
    """The ADS error of an item. pyads gives its text, or the value when there is none."""
    if not isinstance(result, str) or result == ERROR_CODES[0]:
        return 0
    codes = [code for code, text in ERROR_CODES.items() if text == result]
    if len(codes) != 1:
        raise ValueError("the text %r has %d ADS errors" % (result, len(codes)))
    return codes[0]


def known_by_name(plc, name):
    """pyads finds the type of a value by the name of the type. The functions
    for lists do it by the number of the data type, so they know some more:
    enumerations, aliases, LWORD and the 64-bit times."""
    return pyads.AdsSymbol.get_type_from_str(info(plc, name).symbol_type) is not None


def read_value(plc, f):
    name = f["symbol"]
    if known_by_name(plc, name):
        return {"value": plc.read_by_name(name)}
    return {"value": plc.read_list_by_name([name])[name]}


def write_value(plc, f):
    name = f["symbol"]
    if known_by_name(plc, name):
        plc.write_by_name(name, f["value"])
    elif code := item_result(plc.write_list_by_name({name: f["value"]})[name]):
        raise pyads.ADSError(code)
    return {}


def entries(items):
    """The items of a sum command as symbols, which is how pyads takes them."""
    out = {}
    for n, (group, offset, last) in enumerate(items):
        entry = pyads.structs.SAdsSymbolEntry(iGroup=group, iOffs=offset, size=last if isinstance(last, int) else len(last))
        out[str(n)] = entry
    return out


# A structured name gives and takes bytes.
def sum_read(plc, f):
    symbol = entries(f["items"])
    result = pyads_ex.adsSumRead(plc._port, plc._adr, list(symbol), symbol, list(symbol))
    return {"items": [{"adsError": item_result(r), "data": "" if isinstance(r, str) else bytes(r).hex()} for r in result.values()]}


def sum_write(plc, f):
    symbol = entries(f["items"])
    values = {str(n): value for n, (_, _, value) in enumerate(f["items"])}
    result = pyads_ex.adsSumWrite(plc._port, plc._adr, values, symbol, list(symbol))
    return {"items": [{"adsError": item_result(r)} for r in result.values()]}


def subscribe(plc, f):
    """The samples as (FILETIME, bytes)."""
    limit, arrived, samples = f["timeout-ms"] / 1000, queue.Queue(), []

    def got(notification, name):
        _, timestamp, value = plc.parse_notification(notification, None, timestamp_as_filetime=True)
        arrived.put((timestamp, bytes(value)))

    # pyads takes both times in milliseconds here.
    attributes = pyads.NotificationAttrib(info(plc, f["symbol"]).size, f["mode"], max_delay=f["max-delay-ms"], cycle_time=f["cycle-ms"])
    handles = plc.add_device_notification(f["symbol"], attributes, got)
    try:
        samples.append(arrived.get(timeout=limit))
        for value in f["writes"]:
            write_bytes(plc, f["symbol"], value)
            samples.append(arrived.get(timeout=limit))
        while len(samples) < f["count"]:
            samples.append(arrived.get(timeout=limit))
    finally:
        plc.del_device_notification(*handles)
    return samples


def iso(filetime):
    """In units of 100 ns since 1601, as AdsLib gives it."""
    return "%s%dZ" % ((datetime(1601, 1, 1) + timedelta(microseconds=filetime // 10)).isoformat(timespec="microseconds"), filetime % 10)


def subscribe_samples(plc, f):
    return {"samples": [{"data": sample.hex(), "timestamp": iso(timestamp)} for timestamp, sample in subscribe(plc, f)]}


def notify(plc, f):
    f = {**f, "mode": pyads.ADSTRANS_SERVERONCHA, "cycle-ms": 50, "max-delay-ms": 0, "count": 2, "writes": [f["data"]]}
    return {"samples": [sample.hex() for _, sample in subscribe(plc, f)]}


TCP = {"device-info": device_info, "state": state, "write-control": write_control, "read": read, "write": write,
       "read-raw": read_raw, "write-raw": write_raw, "read-write": read_write, "read-value": read_value, "write-value": write_value,
       "symbol-info": symbol_info, "symbols": symbols, "symbol-version": symbol_version,
       "sum-read": sum_read, "sum-write": sum_write,
       "notify": notify, "subscribe": subscribe_samples}


class ConnectFailed(Exception):
    pass


def tcp(operation, f, give_up):
    pyads.set_local_address(f["local-netid"])
    plc = pyads.Connection(f["target-netid"], f["target-port"], "%s:%d" % (f["host"], f["port"]))
    # open() has no limit, and Python cannot interrupt AdsLib: this ends the process.
    limit = threading.Timer(f["timeout-ms"] / 1000, give_up)
    limit.daemon = True
    limit.start()
    try:
        plc.open()
    except pyads.ADSError as e:  # AdsLib has one code for everything that fails here
        raise ConnectFailed(str(e)) from None
    finally:
        limit.cancel()
        limit.join()  # when it is too late, for ever: the process ends
    plc.set_timeout(f["timeout-ms"])
    try:
        return TCP[operation](plc, f)
    finally:
        plc.close()


# ---- the client on UDP, where pyads has a limit of 5 s -----------------------

def identify(f):
    return {"netId": pyads_ex.adsGetNetIdForPLC(f["host"]), "name": None, "version": None}


def add_route(f):
    if not pyads.add_route_to_plc(f["local-netid"], f["route-address"], f["host"], f["username"], f["password"], route_name=f["route-name"]):
        raise pyads.ADSError(0x704)  # what pyads documents as wrong credentials
    return {}


def client(operation, args, give_up):
    """(result, None) or (None, (exit code, error code, ADS error, message))"""
    f = flags(operation, args)
    try:
        if operation in TCP:
            result = tcp(operation, f, give_up)
        else:
            result = identify(f) if operation == "identify" else add_route(f)
        json.dumps(result)
        return result, None
    except ConnectFailed as e:
        return None, (6, "connect-failed", None, str(e))
    except (TimeoutError, queue.Empty) as e:
        return None, (4, "timeout", None, str(e) or "no notification in time")
    except pyads.ADSError as e:
        if e.err_code == 1861:  # ADSERR_CLIENT_SYNCTIMEOUT, from AdsLib itself
            return None, (4, "timeout", None, str(e))
        return None, (1, "ads-error", e.err_code, str(e))
    except Exception as e:  # what the package raises for an answer or a value it cannot handle
        return None, (5, "protocol-error", None, "%s: %s" % (type(e).__name__, e))


# ---- commands ----------------------------------------------------------------

def fixture_path(name):
    if not re.fullmatch(r"[a-z0-9-]+", name):
        raise Usage("no such fixture")
    return Path("/fixtures", name, "fixture.json")


def main(args):
    # AdsLib logs to stdout; it carries documents only.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    def emit(doc):
        print(json.dumps(doc, separators=(",", ":")), file=out, flush=True)

    version, upstream = os.environ.get("ADAPTER_VERSION", "dev"), importlib.metadata.version("pyads")
    command, rest = args[0] if args else "server", args[1:]
    if command == "server":
        return server(rest, emit)
    if command == "client":
        if not rest or rest[0] not in [*CLIENT_OPERATIONS, *UNSUPPORTED]:
            raise Usage("unknown operation")

        def answer(result, error):
            emit({"schemaVersion": "1.0", "adapter": ADAPTER, "operation": rest[0], "ok": error is None, "result": result,
                  "error": error and {"code": error[1], "adsError": error[2], "message": error[3]}})
            return error[0] if error else 0

        if rest[0] in UNSUPPORTED:
            return answer(None, (3, "unsupported", None, "pyads has no function for it"))
        return answer(*client(rest[0], rest[1:], lambda: os._exit(answer(None, (4, "timeout", None, "no connection in time")))))
    if command == "print-capabilities":
        emit({"schemaVersion": "1.0", "adapter": ADAPTER, "adapterVersion": version, "protocol": "ads",
              "upstream": {"name": "pyads (client: AdsLib; server: its own test server)", "version": upstream, "license": "MIT",
                           "independentEngine": False},
              "roles": {"server": True, "client": True}, "clientOperations": list(CLIENT_OPERATIONS),
              "serverOperations": SERVER_OPERATIONS, "fixtures": FIXTURES})
        return 0
    if command == "print-fixture":
        try:
            out.write(fixture_path(rest[0] if rest else "baseline").read_text())
        except (OSError, Usage):
            print("no such fixture", file=sys.stderr)
            return 1
        out.flush()
        return 0
    if command == "version":
        print("%s %s (pyads %s)" % (ADAPTER, version, upstream), file=out, flush=True)
        return 0
    raise Usage("unknown command %s" % command)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Usage as e:
        print("usage: %s" % e, file=sys.stderr)
        sys.exit(2)
