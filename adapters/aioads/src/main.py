# SPDX-License-Identifier: MIT
"""ads-interop adapter for aioads: a client of docs/CONTAINER_CONTRACT.md for
ADS over TCP, and over MQTT with the transport of aioads that uses gmqtt.

aioads resolves a name to an address and uses no handles, so read and write do
that here. It decodes a notification before it gives it; the adapter gives it a
decoder that leaves the bytes as they are, through the interface it has for that.
"""

import asyncio
import importlib.metadata
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from aioads.ads_client import AdsClient
from aioads.ads_notifications import NotificationManager
from aioads.ads_symbol_cache import AdsSymbolCache
from aioads.ads_symbol_parser import ISymbolParser
from aioads.ams_address import AmsAddress
from aioads.commands.ads_add_notification import TransmissionMode
from aioads.commands.ads_read import AdsReadCommand
from aioads.commands.ads_read_device_info import AdsReadDeviceInfo
from aioads.commands.ads_read_write import AdsReadWriteCommand
from aioads.commands.ads_write import AdsWriteCommand
from aioads.commands.ads_write_state import AdsWriteStateCommand
from aioads.commands.errors import AdsCommandError
from aioads.errors import AdsAmsHeaderError
from aioads.functions.ads_enable_route import AdsEnableRoute, RouteSwitch
from aioads.functions.ads_sum_read import AdsSumRead
from aioads.functions.ads_sum_read_write import AdsSumReadWrite
from aioads.functions.ads_symbol_table_version import SymbolTableVersion
from aioads.transport import AdsGMqttTransport, AdsTcpTransport

ADAPTER = "aioads"
OPERATIONS = {
    "device-info": [], "state": [], "read": ["--symbol", "--length"], "write": ["--symbol", "--data"],
    "read-raw": ["--index-group", "--index-offset", "--length"], "write-raw": ["--index-group", "--index-offset", "--data"],
    "read-write": ["--index-group", "--index-offset", "--length", "--data"],
    "write-control": ["--ads-state", "--device-state", "--data"],
    "read-value": ["--symbol"], "symbols": [], "symbol-info": ["--symbol"], "symbol-version": [], "types": [],
    "notify": ["--symbol", "--data"],
    "subscribe": ["--symbol", "--mode", "--cycle-ms", "--max-delay-ms", "--count", "--writes"],
    "sum-read": ["--items"], "sum-read-write": ["--items"], "switch-route": ["--route", "--switch"],
}
UNSUPPORTED = ["sum-write", "call", "read-by-name", "write-value", "sum-read-ex", "sum-read-ex2", "sum-handles", "sum-notify",
               "identify", "add-route", "file-read", "file-write", "file-delete", "file-list", "file-append", "file-rename",
               "system-state", "tool", "log-messages"]


class Usage(Exception):
    """An invocation the contract refuses (exit 2)."""


class Unsupported(Exception):
    pass


class ConnectFailed(Exception):
    pass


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


def mode(flag, value):
    modes = {"on-change": TransmissionMode.ON_CHANGE, "cyclic": TransmissionMode.CYCLIC}
    if value not in modes:
        raise Usage("%s is not on-change or cyclic" % flag)
    return modes[value]


def broker(flag, value):
    host, _, port = value.rpartition(":")
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise Usage("%s is not HOST:PORT" % flag)
    return host, number(1, 65535)(flag, port)


def host(flag, value):
    if not re.fullmatch(r"[A-Za-z0-9.-]+", value):
        raise Usage("%s is not a name or an IPv4 address" % flag)
    return value


def route(flag, value):
    if not re.fullmatch(r"[!-~]+", value):
        raise Usage("%s is not a route" % flag)
    return value


def switch(flag, value):
    return RouteSwitch(number(1, 4)(flag, value))


def network(flag, value):
    if not value or set(value) & set("+#"):
        raise Usage("%s is empty, or has + or #" % flag)
    return value


U32 = number(0, 0xFFFFFFFF)
OVER_TCP, OVER_MQTT = ["--host", "--port"], ["--mqtt", "--mqtt-network"]
COMMON = ["--target-netid", "--target-port", "--local-netid", "--timeout-ms"]
DEFAULTS = {"--port": "48898", "--timeout-ms": "5000", "--writes": ""}
PARSERS = {
    "--host": host, "--port": number(1, 65535),
    "--mqtt": broker, "--mqtt-network": network, "--target-port": number(1, 65535), "--timeout-ms": number(1, 600000),
    "--target-netid": net_id, "--local-netid": net_id, "--length": number(1, 1 << 20), "--index-group": U32, "--index-offset": U32,
    "--ads-state": number(0, 65535), "--device-state": number(0, 65535), "--data": data, "--mode": mode, "--count": number(1, 10000),
    "--route": route, "--switch": switch,
    "--cycle-ms": number(0, 429496), "--max-delay-ms": number(0, 429496),
    "--writes": lambda flag, value: [data(flag, v) for v in value.split(",")] if value else [],
}


def item(operation, text):
    """(index group, index offset, length[, data]) of an item of a sum command"""
    parts = text.split(":")
    if len(parts) != (3 if operation == "sum-read" else 4):
        raise Usage("--items %s has not the parts of %s" % (text, operation))
    parse = [U32, U32, number(1, 1 << 20), data]
    return [p("--items", part) for p, part in zip(parse, parts)]


def flags(operation, args):
    """The values of the flags, without the dashes."""
    if len(args) % 2:
        raise Usage("%s needs a value" % args[-1])
    values = dict(zip(args[::2], args[1::2]))
    known = (OVER_MQTT if "--mqtt" in values else OVER_TCP) + COMMON + OPERATIONS[operation]
    for flag in values:
        if flag not in known:
            raise Usage("unknown flag %s" % flag)
    optional = [*DEFAULTS, *(["--data"] if operation == "write-control" else [])]
    for flag in known:
        if flag not in values and flag not in optional:
            raise Usage("%s is required" % flag)
    f = {flag[2:]: PARSERS.get(flag, lambda _, v: v)(flag, values.get(flag, DEFAULTS.get(flag)))
         for flag in known if flag in values or flag in DEFAULTS}
    if operation in ("sum-read", "sum-read-write"):
        f["items"] = [item(operation, i) for i in f["items"].split(",")]
    if operation == "subscribe" and len(f["writes"]) >= f["count"]:
        raise Usage("--count has no sample for each of --writes")
    return f


# ---- the operations ----------------------------------------------------------

class Bytes(ISymbolParser):
    """A decoder of aioads that leaves a value as it is."""

    def parse(self, data_type, type_name, raw_data):
        return raw_data.read(raw_data.length)

    def update_datatypes(self, data_types):
        pass


PLAIN = re.compile(r"BOOL|BYTE|L?REAL|D?WORD|LWORD|U?[SDL]?INT|L?TIME|L?DATE|L?TIME_OF_DAY|L?TOD|L?DATE_AND_TIME|L?DT|W?STRING\(\d+\)")


def at(c):
    return {"transport": c.transport, "ams_address": c.dst_address}


async def device_info(c, f):
    i = await AdsReadDeviceInfo(**at(c)).request()
    return {"name": i.device_name, "version": {"major": i.major_version, "minor": i.minor_version, "build": i.version_build}}


async def state(c, f):
    s = await c.read_state()
    return {"adsState": int(s.ads_state), "deviceState": int(s.device_state)}


async def write_control(c, f):
    if f.get("data"):
        raise Unsupported("aioads takes no data here")
    await AdsWriteStateCommand(**at(c), ads_state=f["ads-state"], device_state=f["device-state"]).request()
    return {}


async def read_at(c, group, offset, length):
    _, stream = await AdsReadCommand(**at(c), idx_group=group, idx_offset=offset, length=length).request()
    return {"data": stream.read(stream.length).hex()}


async def write_at(c, group, offset, value):
    await AdsWriteCommand(**at(c), idx_group=group, idx_offset=offset, payload=value).request()
    return {}


async def read(c, f):
    i = await c.read_symbol_info_by_name(f["symbol"])
    return await read_at(c, i.idx_group, i.idx_offset, f["length"])


async def write(c, f):
    i = await c.read_symbol_info_by_name(f["symbol"])
    return await write_at(c, i.idx_group, i.idx_offset, f["data"])


async def read_raw(c, f):
    return await read_at(c, f["index-group"], f["index-offset"], f["length"])


async def write_raw(c, f):
    return await write_at(c, f["index-group"], f["index-offset"], f["data"])


async def read_write(c, f):
    _, stream = await AdsReadWriteCommand(**at(c), idx_group=f["index-group"], idx_offset=f["index-offset"], read_length=f["length"],
                                          write_length=len(f["data"]), write_data=f["data"]).request()
    return {"data": stream.read(stream.length).hex()}


async def read_value(c, f):
    # connect() of the client loads the types and hides that a device refuses them. The elements of an array are None then,
    # so that is an error here, but for the types that need no other one.
    try:
        c.parser.update_datatypes(await c.get_symbol_datatypes())
    except AdsCommandError:
        if not PLAIN.fullmatch((await c.read_symbol_info_by_name(f["symbol"])).type_name):
            raise
    return {"value": await c.read_symbol_by_name(f["symbol"])}


def entry(i):
    return {"name": i.symbol_name, "type": i.type_name, "size": i.idx_length, "indexGroup": i.idx_group, "indexOffset": i.idx_offset}


async def symbols(c, f):
    return {"symbols": [entry(i) for i in await c.get_symbols()]}


async def symbol_info(c, f):
    return entry(await c.read_symbol_info_by_name(f["symbol"]))


async def symbol_version(c, f):
    return {"version": await SymbolTableVersion(**at(c)).execute()}


async def types(c, f):
    return {"types": [{"name": t.name, "size": t.size,
                       "members": [{"name": m.name, "type": m.type_name, "size": m.size, "offset": m.offs} for m in t.sub_items]}
                      for t in await c.get_symbol_datatypes()]}


def results(answers):
    return {"items": [{"adsError": int(h.error_code), "data": s.read(s.length).hex() if h.error_code.ok else ""} for h, s in answers]}


async def sum_read(c, f):
    commands = [AdsReadCommand(**at(c), idx_group=g, idx_offset=o, length=n) for g, o, n in f["items"]]
    return results(await AdsSumRead(**at(c), dispatcher=c.dispatcher, commands=commands, batch_size=c.sum_batch_size).execute())


async def sum_read_write(c, f):
    commands = [AdsReadWriteCommand(**at(c), idx_group=g, idx_offset=o, read_length=n, write_length=len(d), write_data=d)
                for g, o, n, d in f["items"]]
    return results(await AdsSumReadWrite(**at(c), dispatcher=c.dispatcher, commands=commands, batch_size=c.sum_batch_size).execute())


async def switch_route(c, f):
    await AdsEnableRoute(**at(c), route=f["route"], switch=f["switch"]).execute()
    return {}


async def samples(c, f):
    """The samples as (FILETIME, bytes)."""
    limit, arrived, out = f["timeout-ms"] / 1000, asyncio.Queue(), []

    async def got(values):
        for v in values:
            arrived.put_nowait((v.timestamp, v.value))

    async def sample():
        out.append(await asyncio.wait_for(arrived.get(), limit))

    cache = AdsSymbolCache(transport=c.transport, dispatcher=c.dispatcher, dst_address=c.dst_address, batch_size=c.sum_batch_size)
    manager = NotificationManager(transport=c.transport, dst_address=c.dst_address, symbol_cache=cache, parser=Bytes())
    async with manager.create_notification(f["symbol"], got, f["mode"], f["cycle-ms"], f["max-delay-ms"]):
        await sample()
        for value in f["writes"]:
            await write(c, {**f, "data": value})
            await sample()
        while len(out) < f["count"]:
            await sample()
    return out


def iso(filetime):
    """In units of 100 ns since 1601, as aioads gives it."""
    return "%s%dZ" % ((datetime(1601, 1, 1) + timedelta(microseconds=filetime // 10)).isoformat(timespec="microseconds"), filetime % 10)


async def subscribe(c, f):
    return {"samples": [{"data": d.hex(), "timestamp": iso(t)} for t, d in await samples(c, f)]}


async def notify(c, f):
    f = {**f, "mode": TransmissionMode.ON_CHANGE, "cycle-ms": 50, "max-delay-ms": 0, "count": 2, "writes": [f["data"]]}
    return {"samples": [d.hex() for _, d in await samples(c, f)]}


RUN = {"device-info": device_info, "state": state, "write-control": write_control, "read": read, "write": write, "read-raw": read_raw,
       "write-raw": write_raw, "read-write": read_write, "read-value": read_value, "symbols": symbols, "symbol-info": symbol_info,
       "symbol-version": symbol_version, "types": types, "sum-read": sum_read, "sum-read-write": sum_read_write, "notify": notify,
       "subscribe": subscribe, "switch-route": switch_route}


async def run(operation, f):
    limit, source = f["timeout-ms"] / 1000, AmsAddress(net_id=f["local-netid"], port=32768 + os.getpid() % 16384)
    if "mqtt" in f:
        transport = AdsGMqttTransport(source, "ads-interop", "mqtt://%s:%d" % f["mqtt"], f["mqtt-network"])
    else:
        transport = AdsTcpTransport(source, f["host"], f["port"])
    transport.REQUEST_TIMEOUT = limit
    target = AmsAddress(net_id=f["target-netid"], port=f["target-port"])
    client = AdsClient.create_from_transport(transport=transport, dst=target)
    try:
        async with asyncio.timeout(limit):
            await transport.connect()
    except OSError as e:
        raise ConnectFailed(str(e)) from None
    try:
        if "mqtt" in f:
            # A request to a device that is not there yet is refused by aioads. The documents of the network arrive one by one.
            async with asyncio.timeout(limit):
                while not transport.remotes.get(target.net_id):
                    await asyncio.sleep(0.01)
        return await RUN[operation](client, f)
    finally:
        await transport.disconnect()


def client(operation, args):
    """(result, None) or (None, (exit code, error code, ADS error, message))"""
    f = flags(operation, args)
    try:
        result = asyncio.run(run(operation, f))
        json.dumps(result)
        return result, None
    except ConnectFailed as e:
        return None, (6, "connect-failed", None, str(e))
    except Unsupported as e:
        return None, (3, "unsupported", None, str(e))
    except TimeoutError as e:
        return None, (4, "timeout", None, str(e) or "no answer in time")
    except (AdsCommandError, AdsAmsHeaderError) as e:
        return None, (1, "ads-error", int(e.error_code), str(e))
    except Exception as e:  # what the package raises for an answer it cannot handle
        return None, (5, "protocol-error", None, "%s: %s" % (type(e).__name__, e))


# ---- commands ----------------------------------------------------------------

def fixture_path(name):
    if not re.fullmatch(r"[a-z0-9-]+", name):
        raise Usage("no such fixture")
    return Path("/fixtures", name, "fixture.json")


def main(args):
    logging.basicConfig(stream=sys.stderr, level=logging.ERROR)

    def emit(doc):
        print(json.dumps(doc, separators=(",", ":")), flush=True)

    version, upstream = os.environ.get("ADAPTER_VERSION", "dev"), importlib.metadata.version("aioads")
    command, rest = args[0] if args else "", args[1:]
    if command == "server":
        print("aioads has no server", file=sys.stderr)
        return 3
    if command == "client":
        if not rest or rest[0] not in [*OPERATIONS, *UNSUPPORTED]:
            raise Usage("unknown operation")
        result, error = (None, (3, "unsupported", None, "aioads has no function for it")) if rest[0] in UNSUPPORTED else client(rest[0], rest[1:])
        emit({"schemaVersion": "1.0", "adapter": ADAPTER, "operation": rest[0], "ok": error is None, "result": result,
              "error": error and {"code": error[1], "adsError": error[2], "message": error[3]}})
        return error[0] if error else 0
    if command == "print-capabilities":
        emit({"schemaVersion": "1.0", "adapter": ADAPTER, "adapterVersion": version, "protocol": "ads",
              "upstream": {"name": "aioads", "version": upstream, "license": "MIT", "independentEngine": True},
              "roles": {"server": False, "client": True}, "clientOperations": list(OPERATIONS), "mqtt": ["client"], "tcp": True})
        return 0
    if command == "print-fixture":
        try:
            sys.stdout.write(fixture_path(rest[0] if rest else "baseline").read_text())
        except (OSError, Usage):
            print("no such fixture", file=sys.stderr)
            return 1
        return 0
    if command == "version":
        print("%s %s (aioads %s)" % (ADAPTER, version, upstream))
        return 0
    raise Usage("unknown command %s" % command)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Usage as e:
        print("usage: %s" % e, file=sys.stderr)
        sys.exit(2)
