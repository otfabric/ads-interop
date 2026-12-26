#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of how scripts/wire.py reads packets, with packets written out by hand."""

import struct
import unittest

import wire


def packet(way, command, payload, invoke=1, error=0, at=0):
    return "%s %d %s" % (way, at, (bytes(16) + struct.pack("<HHIII", command, 4, len(payload), error, invoke) + payload).hex())


ADD = struct.pack("<IIIIII", 0xF005, 7, 2, 3, 200, 100) + bytes(16)


class Wire(unittest.TestCase):
    def read(self, *lines):
        seen, timing = {}, set()
        self.intervals = []
        wire.read("ready\n" + "\n".join(lines), "a", "b", seen, timing, self.intervals)
        return {f: sorted(who) for f, who in seen.items()}, timing

    def test_a_subscription(self):
        seen, timing = self.read(packet(">", 6, ADD), packet("<", 6, bytes(8)), packet("<", 8, bytes(8), invoke=0))
        self.assertEqual(seen, {f: ["a client", "b server"] for f in ("command.add-notification", "notification.cyclic", "command.notification")})
        self.assertEqual(timing, {("a", "single", 3, 200, 100)})

    def test_the_distance_of_samples(self):
        def samples(at, *stamps):
            body = struct.pack("<I", len(stamps)) + b"".join(struct.pack("<QIIIH", s, 1, 9, 2, 0) for s in stamps)
            return packet("<", 8, struct.pack("<I", len(body)) + body, invoke=0, at=at)

        answer = packet("<", 6, struct.pack("<II", 0, 9))
        self.read(packet(">", 6, ADD), answer, samples(5_000_000, 1_000_000, 2_000_000), samples(205_000_000, 3_000_000))
        self.assertEqual(self.intervals, [("a", "b", 3, 100.0, 200.0)])
        self.read(packet(">", 6, ADD), answer, samples(5, 1))
        self.assertEqual(self.intervals, [("a", "b", 1, None, None)])

    def test_a_sum_of_subscriptions(self):
        payload = struct.pack("<IIII", 0xF085, 2, 16, 80) + ADD + ADD[:12] + struct.pack("<III", 4, 5, 6) + bytes(16)
        seen, timing = self.read(packet(">", 9, payload), packet("<", 9, bytes(4)))
        self.assertIn("sum.add-notification", seen)
        self.assertEqual(timing, {("a", "sum", 3, 200, 100), ("a", "sum", 4, 5, 6)})

    def test_an_error_shows_no_server(self):
        request = packet(">", 9, struct.pack("<IIII", 0xF003, 0, 4, 0))
        for answer in (packet("<", 9, struct.pack("<I", 0x710)), packet("<", 9, b"", error=6), packet("<", 9, bytes(4), invoke=2)):
            self.assertEqual(self.read(request, answer)[0], {"command.read-write": ["a client"], "symbol.handle-get": ["a client"]})

    def test_every_feature_is_known(self):
        ids = {f["id"] for c in __import__("functionality").read_json(wire.selftest.ROOT / "docs/functionality/features.json")["categories"] for f in c["features"]}
        self.assertLessEqual({*wire.COMMANDS.values(), *wire.GROUPS.values(), *wire.MODES.values()}, ids)


if __name__ == "__main__":
    unittest.main()
