#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of what scripts/retry.sh repeats, with a server that refuses at first."""

import os
import shutil
import subprocess
import sys
import tempfile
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

    def test_a_wrong_checksum(self):
        """A download with another checksum is fetched again, and never accepted: it stays an error."""
        script = 'echo x >> "$1"; [ $(wc -l < "$1") -ge "$2" ] || { echo "ERROR: digest mismatch sha256:aa: sha256:0d" >&2; exit 1; }'
        for good_at, code, runs in [(2, 0, 2), (9, 1, 3)]:
            with self.subTest(good_at), tempfile.TemporaryDirectory() as tmp:
                count = Path(tmp) / "count"
                done = subprocess.run([RETRY, "sh", "-c", script, "sh", str(count), str(good_at)],
                                      env={**os.environ, "RETRY_ATTEMPTS": "3", "RETRY_DELAY": "0"}, capture_output=True, text=True, timeout=60)
                self.assertEqual((done.returncode, len(count.read_text().splitlines())), (code, runs), done.stderr)

    def attempts(self, line, to, **env):
        """The exit code for a command that prints this line and fails, and how often it ran."""
        with tempfile.TemporaryDirectory() as tmp:
            count = Path(tmp) / "count"
            script = 'echo x >> "$1"; echo "$2" >' + to + "; exit 1"
            done = subprocess.run([RETRY, "sh", "-c", script, "sh", count, line],
                                  env={**os.environ, "RETRY_ATTEMPTS": "2", "RETRY_DELAY": "0", **env},
                                  capture_output=True, text=True, timeout=60)
            return done.returncode, len(count.read_text().splitlines())

    def test_the_whole_output_is_read_before_it_decides(self):
        """A tee that is slower than the command: what it has not written yet is not "no reason to repeat"."""
        with tempfile.TemporaryDirectory() as tmp:
            slow = Path(tmp) / "tee"
            slow.write_text('#!/bin/sh\nsleep 0.3\nexec "%s" "$@"\n' % shutil.which("tee"))
            slow.chmod(0o755)
            path = tmp + os.pathsep + os.environ["PATH"]
            for to in ("&1", "&2"):
                with self.subTest(to):
                    line = "received unexpected HTTP status: 503 Service Unavailable"
                    self.assertEqual(self.attempts(line, to, PATH=path), (1, 2))
                    self.assertEqual(self.attempts("a build that is broken", to, PATH=path), (1, 1))

    def test_the_streams_stay_apart(self):
        done = subprocess.run([RETRY, "sh", "-c", "echo out; echo err >&2; cat; exit 3"], input="in\n",
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (3, "out\nin\n", "err\n"))



class Commit(unittest.TestCase):
    """What scripts/latest-upstream.py prints as a commit goes into a command of the workflow."""

    def test_only_a_commit(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("latest_upstream", RETRY.parent / "latest-upstream.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sha = "86429369ae9ab01c51ab12c551fb72a7a7caa398"
        self.assertEqual(module.commit(sha), sha)
        for bad in ("", None, sha[:39], sha + "0", sha.upper(), sha[:39] + "\n", "$(id)" + sha[5:], sha[:20] + '";x="' + sha[25:]):
            self.assertEqual(module.commit(bad), "", bad)
        self.assertIsNone(module.key("1.2.3; id"))
        self.assertIsNone(module.key("1.2.3-rc1"))


if __name__ == "__main__":
    unittest.main()
