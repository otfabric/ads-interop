#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of scripts/join-images.sh and scripts/push-image.sh, which never replace a published tag, with a docker that only plays a registry."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

JOIN = Path(__file__).resolve().parent / "join-images.sh"
PUSH = JOIN.with_name("push-image.sh")
# $REGISTRY has a file for each reference, with its digests: one line is a single image, more are an index.
DOCKER = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args, registry = sys.argv[3:], Path(os.environ["REGISTRY"])
place = lambda ref: registry / ref.replace("/", "_")
if sys.argv[1] == "image":  # inspect: the id is the name of the local image
    print(sys.argv[-1])
    sys.exit(0)
if sys.argv[1] in ("tag", "push"):
    with (registry / "log").open("a") as log:
        log.write(" ".join(sys.argv[1:]) + "\n")
    sys.exit(0)
if args[0] == "create":
    tag, sources = args[2], args[3:]
    place(tag).write_text("".join(place(s).read_text() for s in sources))
    sys.exit(0)
if os.environ.get("BROKEN") and args[-1].endswith(os.environ["BROKEN"]):
    sys.exit("ERROR: denied: permission_denied")
if not place(args[-1]).exists():
    sys.exit("ERROR: %s: not found" % args[-1])
digests = place(args[-1]).read_text().split()
if "--raw" in args:
    print(json.dumps({"manifests": [{"digest": d} for d in digests]} if len(digests) > 1 else {"config": {"digest": digests[0].replace("sha256:", "sha256:config-")}}))
else:
    print(digests[0])
"""


class Join(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.registry = Path(tmp.name) / "registry"
        self.registry.mkdir()
        docker = Path(tmp.name) / "docker"
        docker.write_text(DOCKER)
        docker.chmod(0o755)
        self.env = {**os.environ, "PATH": "%s:%s" % (tmp.name, os.environ["PATH"]), "REGISTRY": str(self.registry), "RETRY_DELAY": "0"}
        self.put("b1-amd64", "sha256:a1")
        self.put("b1-arm64", "sha256:b1", "sha256:b1-provenance")

    def put(self, tag, *digests):
        (self.registry / ("r_x:" + tag)).write_text("".join(d + "\n" for d in digests))

    def join(self, *sources, **env):
        return subprocess.run([JOIN, "r/x:v1", *("r/x:" + s for s in sources)], env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def published(self):
        path = self.registry / "r_x:v1"
        return path.read_text().split() if path.exists() else None

    def test_a_new_tag(self):
        self.assertEqual(self.join("b1-amd64", "b1-arm64").returncode, 0)
        self.assertEqual(self.published(), ["sha256:a1", "sha256:b1", "sha256:b1-provenance"])

    def test_the_same_run_again(self):
        self.join("b1-amd64", "b1-arm64")
        done = self.join("b1-amd64", "b1-arm64")
        self.assertEqual((done.returncode, done.stdout), (0, "ok   r/x:v1 has these images already\n"))

    def test_other_images_do_not_replace_it(self):
        self.join("b1-amd64", "b1-arm64")
        before = self.published()
        self.put("b2-amd64", "sha256:a2")
        done = self.join("b2-amd64", "b1-arm64")
        self.assertEqual(done.returncode, 1)
        self.assertIn("a published tag is not replaced", done.stderr)
        self.assertEqual(self.published(), before)

    def test_a_registry_that_does_not_say(self):
        for broken, why in ((":v1", "is not known"), ("b1-arm64", "denied")):
            with self.subTest(broken):
                done = self.join("b1-amd64", "b1-arm64", BROKEN=broken)
                self.assertEqual(done.returncode, 1)
                self.assertIn(why, done.stderr)
                self.assertIsNone(self.published())

    def test_a_missing_architecture(self):
        self.assertEqual(self.join("b1-amd64", "b9-arm64").returncode, 1)
        self.assertIsNone(self.published())

    def test_usage(self):
        self.assertEqual(self.join().returncode, 2)

    def push(self, image, **env):
        done = subprocess.run([PUSH, image, "r/x:b1-amd64"], env={**self.env, **env}, capture_output=True, text=True, timeout=60)
        log = self.registry / "log"
        return done, log.read_text().splitlines() if log.exists() else []

    def test_push_a_free_tag(self):
        (self.registry / "r_x:b1-amd64").unlink()
        done, did = self.push("sha256:config-new")
        self.assertEqual((done.returncode, did), (0, ["tag sha256:config-new r/x:b1-amd64", "push --quiet r/x:b1-amd64"]))

    def test_push_the_same_image_again(self):
        for image in ("sha256:config-a1", "sha256:a1"):  # the id is that of the configuration, or of the manifest
            with self.subTest(image):
                done, did = self.push(image)
                self.assertEqual((done.returncode, done.stdout, did), (0, "ok   r/x:b1-amd64 is this image already\n", []))

    def test_push_another_image_replaces_nothing(self):
        done, did = self.push("sha256:config-a2")
        self.assertEqual((done.returncode, did), (1, []))
        self.assertIn("a published tag is not replaced", done.stderr)

    def test_push_when_the_registry_does_not_say(self):
        done, did = self.push("sha256:config-a1", BROKEN=":b1-amd64")
        self.assertEqual((done.returncode, did), (1, []))
        self.assertIn("is not known", done.stderr)

    def test_push_usage(self):
        self.assertEqual(subprocess.run([PUSH, "one"], env=self.env, capture_output=True, timeout=60).returncode, 2)


if __name__ == "__main__":
    unittest.main()
