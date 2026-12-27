#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Checks the fixtures and computes the bytes of their symbols.

    fixture.py check                 every fixture under fixtures/
    fixture.py data <symbol> [json]  the bytes of a baseline symbol, in hex, with
                                     its own value or the JSON value given
    fixture.py value <symbol>        its value as JSON
    fixture.py calls                 the bytes of every call of the fixture
                                     "methods": input and result, in hex

The encoder is written from the published sizes of the IEC 61131-3 types and
shares no code with an adapter, so it is the reference for what they return.
"""

import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRIMITIVES = {"BOOL": "<?", "BYTE": "<B", "SINT": "<b", "INT": "<h", "UINT": "<H", "DINT": "<i",
              "UDINT": "<I", "LINT": "<q", "REAL": "<f", "LREAL": "<d",
              "WORD": "<H", "DWORD": "<I", "LWORD": "<Q", "USINT": "<B", "ULINT": "<Q",
              # Milliseconds, and seconds since 1970; those with an L are nanoseconds.
              "TIME": "<I", "TIME_OF_DAY": "<I", "DATE": "<I", "DATE_AND_TIME": "<I",
              "LTIME": "<Q", "LTIME_OF_DAY": "<Q", "LDATE": "<Q", "LDATE_AND_TIME": "<Q"}
STRUCTURES = ("struct", "function-block")


def array(name):
    """([(low, high) of each dimension], element type) of an array type, or None."""
    m = re.fullmatch(r"ARRAY \[([-0-9.,]+)\] OF (.+)", name)
    return m and ([tuple(map(int, d.split(".."))) for d in m[1].split(",")], m[2])


def element(bounds, inner):
    """The type of value[i] of an array: the element, or the array of the other dimensions."""
    return "ARRAY [%s] OF %s" % (",".join("%d..%d" % b for b in bounds[1:]), inner) if bounds[1:] else inner


def layout(types, name):
    """(size, alignment) of a type."""
    if name in PRIMITIVES:
        size = struct.calcsize(PRIMITIVES[name])
        return size, size
    if m := re.fullmatch(r"(W?)STRING\((\d+)\)", name):
        unit = 2 if m[1] else 1
        return unit * (int(m[2]) + 1), unit
    if found := array(name):
        bounds, inner = found
        size, align = layout(types, element(bounds, inner))
        return size * (bounds[0][1] - bounds[0][0] + 1), align
    t = types[name]
    if t["kind"] == "union":
        sizes, aligns = zip(*(layout(types, m["type"]) for m in t["members"]))
        return -(-max(sizes) // max(aligns)) * max(aligns), max(aligns)
    if t["kind"] not in STRUCTURES:
        return layout(types, t["base"])
    end, align = 0, 1
    for member, offset, _ in placed(types, t):
        size, a = (1, 1) if member["type"] == "BIT" else layout(types, member["type"])
        end, align = offset + size, max(align, a)
    return -(-end // align) * align, align


def placed(types, t):
    """(member, offset, bit) of each member that has a place: a property has none.
    BITs in a row share bytes, the first one in the lowest bit; bit is None for others."""
    end, bits = 0, 0  # bits: how many follow end
    for member in t["members"]:
        if member.get("property"):
            continue
        if member["type"] == "BIT":
            yield member, end + bits // 8, bits % 8
            bits += 1
            continue
        end, bits = end + -(-bits // 8), 0
        size, align = layout(types, member["type"])
        end = -(-end // align) * align
        yield member, end, None
        end += size


def encode(types, name, value):
    if name in PRIMITIVES:
        return struct.pack(PRIMITIVES[name], value)
    if m := re.fullmatch(r"(W?)STRING\((\d+)\)", name):
        raw = value.encode("utf-16-le" if m[1] else "latin-1")
        size = layout(types, name)[0]
        if len(raw) >= size:
            raise ValueError("%r does not fit %s" % (value, name))
        return raw.ljust(size, b"\0")
    if found := array(name):
        bounds, inner = found
        if len(value) != bounds[0][1] - bounds[0][0] + 1:
            raise ValueError("%s has %d elements" % (name, len(value)))
        return b"".join(encode(types, element(bounds, inner), v) for v in value)
    t = types[name]
    if t["kind"] == "enum" and value not in t["values"].values():
        raise ValueError("%s has no value %r" % (name, value))
    if t["kind"] == "union":
        # Every member is the same memory, so all values have to say the same.
        if list(value) != [m["name"] for m in t["members"]]:
            raise ValueError("%s has other members" % name)
        parts = [encode(types, m["type"], value[m["name"]]) for m in t["members"]]
        whole = max(parts, key=len)
        if any(not whole.startswith(p) for p in parts):
            raise ValueError("%s: the members do not have the same bytes" % name)
        return whole.ljust(layout(types, name)[0], b"\0")
    if t["kind"] not in STRUCTURES:
        return encode(types, t["base"], value)
    if list(value) != [m["name"] for m in t["members"]]:
        raise ValueError("%s has other members" % name)
    out = bytearray(layout(types, name)[0])
    for member, offset, bit in placed(types, t):
        if bit is not None:
            out[offset] |= bool(value[member["name"]]) << bit
            continue
        raw = encode(types, member["type"], value[member["name"]])
        out[offset:offset + len(raw)] = raw
    return bytes(out)


def load(path):
    doc = json.loads(path.read_text())
    return doc, {t["name"]: t for t in doc["types"]}


def call_data(types, method, call):
    """(input, result) of a call: the inputs in the order of the declaration, and
    the return value followed by the outputs, one after the other without padding.
    Beckhoff publishes no layout; see docs/COMPATIBILITY.md for who agrees with it."""
    inputs = [p for p in method["parameters"] if p["direction"] != "out"]
    outputs = [p for p in method["parameters"] if p["direction"] != "in"]
    if set(call["arguments"]) != {p["name"] for p in inputs} or set(call["outputs"]) != {p["name"] for p in outputs}:
        raise ValueError("%s has other parameters" % method["name"])
    if method["returns"] is None and call["returnValue"] is not None:
        raise ValueError("%s returns nothing" % method["name"])
    result = encode(types, method["returns"], call["returnValue"]) if method["returns"] else b""
    return (b"".join(encode(types, p["type"], call["arguments"][p["name"]]) for p in inputs),
            result + b"".join(encode(types, p["type"], call["outputs"][p["name"]]) for p in outputs))


INDEX_GROUP = 0x4020


def symbols(doc, types):
    """The symbol list a server answers: in the order of the fixture, in index
    group 0x4020, one after the other without gaps from offset 0."""
    out, offset = [], 0
    for s in doc["symbols"]:
        size = layout(types, s["type"])[0]
        out.append({"name": s["name"], "type": s["type"], "size": size, "indexGroup": INDEX_GROUP, "indexOffset": offset})
        offset += size
    return out


def declared(doc, types):
    """The declared structures as the operation "types" gives them: size, members and their offsets."""
    out = []
    for t in doc["types"]:
        if t["kind"] == "struct":
            members = [{"name": m["name"], "type": m["type"], "size": layout(types, m["type"])[0], "offset": offset}
                       for m, offset, _ in placed(types, t)]
            out.append({"name": t["name"], "size": layout(types, t["name"])[0], "members": members})
    return out


def check(path):
    doc, types = load(path)
    try:
        import jsonschema
        jsonschema.validate(doc, json.loads((ROOT / "fixtures/schema/ads-fixture.schema.json").read_text()))
    except ImportError:
        print("note: no jsonschema package, %s is not checked against the schema" % path.name)
    if doc["name"] != path.parent.name:
        raise ValueError("the name is not the directory name")
    names = [s["name"].lower() for s in doc["symbols"]]
    if len(set(names)) != len(names):
        raise ValueError("duplicate symbol")
    for s in doc["symbols"]:
        if s["type"] == "VARIANT":  # its bytes depend on its value, and a consumer has to know them
            if s["value"] is not None:
                encode(types, s["value"]["type"], s["value"]["value"])
            continue
        if len(encode(types, s["type"], s["value"])) != layout(types, s["type"])[0]:
            raise ValueError("%s: wrong size" % s["name"])
    for t in doc["types"]:
        for method in t.get("methods", []):
            for call in method["calls"]:
                call_data(types, method, call)
        if "program" in t and any(method["calls"] for method in t["methods"]):
            raise ValueError("%s has a program and recorded calls" % t["name"])


def main(argv):
    if argv == ["check"]:
        paths = sorted((ROOT / "fixtures").glob("*/fixture.json"))
        for path in paths:
            check(path)
            print("ok   %s" % path.relative_to(ROOT))
        return 0 if paths else 1
    if len(argv) >= 2 and argv[0] in ("data", "value"):
        doc, types = load(ROOT / "fixtures/baseline/fixture.json")
        symbol = next(s for s in doc["symbols"] if s["name"] == argv[1])
        value = json.loads(argv[2]) if len(argv) > 2 else symbol["value"]
        print(encode(types, symbol["type"], value).hex() if argv[0] == "data"
              else json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
        return 0
    if argv == ["calls"]:
        doc, types = load(ROOT / "fixtures/methods/fixture.json")
        for t in doc["types"]:
            for method in t.get("methods", []):
                for call in method["calls"]:
                    print(t["name"], method["name"], *(b.hex() or "-" for b in call_data(types, method, call)))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
