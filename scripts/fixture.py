#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Checks the fixtures and computes the bytes of their symbols.

    fixture.py check                 every fixture under fixtures/
    fixture.py data <symbol> [json]  the bytes of a baseline symbol, in hex, with
                                     its own value or the JSON value given
    fixture.py value <symbol>        its value as JSON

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
              "UDINT": "<I", "LINT": "<q", "REAL": "<f", "LREAL": "<d"}


def layout(types, name):
    """(size, alignment) of a type."""
    if name in PRIMITIVES:
        size = struct.calcsize(PRIMITIVES[name])
        return size, size
    if m := re.fullmatch(r"(W?)STRING\((\d+)\)", name):
        unit = 2 if m[1] else 1
        return unit * (int(m[2]) + 1), unit
    if m := re.fullmatch(r"ARRAY \[(-?\d+)\.\.(-?\d+)\] OF (.+)", name):
        size, align = layout(types, m[3])
        return size * (int(m[2]) - int(m[1]) + 1), align
    t = types[name]
    if t["kind"] != "struct":
        return layout(types, t["base"])
    end, align = 0, 1
    for member in t["members"]:
        s, a = layout(types, member["type"])
        end, align = -(-end // a) * a + s, max(align, a)
    return -(-end // align) * align, align


def encode(types, name, value):
    if name in PRIMITIVES:
        return struct.pack(PRIMITIVES[name], value)
    if m := re.fullmatch(r"(W?)STRING\((\d+)\)", name):
        raw = value.encode("utf-16-le" if m[1] else "latin-1")
        size = layout(types, name)[0]
        if len(raw) >= size:
            raise ValueError("%r does not fit %s" % (value, name))
        return raw.ljust(size, b"\0")
    if m := re.fullmatch(r"ARRAY \[(-?\d+)\.\.(-?\d+)\] OF (.+)", name):
        if len(value) != int(m[2]) - int(m[1]) + 1:
            raise ValueError("%s has %d elements" % (name, len(value)))
        return b"".join(encode(types, m[3], v) for v in value)
    t = types[name]
    if t["kind"] == "enum" and value not in t["values"].values():
        raise ValueError("%s has no value %r" % (name, value))
    if t["kind"] != "struct":
        return encode(types, t["base"], value)
    if list(value) != [m["name"] for m in t["members"]]:
        raise ValueError("%s has other members" % name)
    out = b""
    for member in t["members"]:
        align = layout(types, member["type"])[1]
        out = out.ljust(-(-len(out) // align) * align, b"\0") + encode(types, member["type"], value[member["name"]])
    return out.ljust(layout(types, name)[0], b"\0")


def load(path):
    doc = json.loads(path.read_text())
    return doc, {t["name"]: t for t in doc["types"]}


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
        if len(encode(types, s["type"], s["value"])) != layout(types, s["type"])[0]:
            raise ValueError("%s: wrong size" % s["name"])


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
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
