#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of what scripts/retry.sh repeats, with a server that refuses at first."""

import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

RETRY = Path(__file__).resolve().parent / "retry.sh"
FETCH = "import sys, urllib.request; print(urllib.request.urlopen(sys.argv[1], timeout=10).read().decode())"


class Retry(unittest.TestCase):
    def fetch(self, *answers):
        """Fetches from a server that gives these statuses in turn; the result and the number of requests."""
        left, seen = list(answers), []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_response(left.pop(0))
                self.end_headers()
                self.wfile.write(b"latest=1.2.3")

            def log_message(self, *_):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        done = subprocess.run(
            [RETRY, sys.executable, "-c", FETCH, f"http://127.0.0.1:{server.server_port}/"],
            env={**os.environ, "RETRY_ATTEMPTS": "3", "RETRY_DELAY": "0", "no_proxy": "127.0.0.1"},
            capture_output=True, text=True, timeout=60,
        )
        return done, len(seen)

    def test_a_registry_that_recovers(self):
        for status in (429, 500, 503):
            with self.subTest(status):
                done, requests = self.fetch(status, 200)
                self.assertEqual((done.returncode, done.stdout, requests), (0, "latest=1.2.3\n", 2), done.stderr)

    def test_a_registry_that_stays_down(self):
        done, requests = self.fetch(429, 429, 429)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual((done.stdout, requests), ("", 3))

    def test_a_wrong_address_is_not_repeated(self):
        done, requests = self.fetch(404)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual((done.stdout, requests), ("", 1))


if __name__ == "__main__":
    unittest.main()
