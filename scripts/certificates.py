#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Makes certificates for the tests of Secure ADS, with the openssl command.

    scripts/certificates.py <directory> NAME=ADDRESS[,ADDRESS...]...

It writes ca.pem, other-ca.pem, and for each NAME a certificate for its IP
addresses with its key: NAME.pem, signed by the CA, and other-NAME.pem, signed
by the other one. They are for tests only: anyone on this machine can read the
keys, as the user of the images has to.
"""

import subprocess
import sys
from pathlib import Path


def openssl(*args):
    p = subprocess.run(["openssl", *map(str, args)], capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError("openssl %s: %s" % (args[0], p.stderr.strip()[-300:]))


KEY = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes"]


def make(directory, names):
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    for ca, prefix in (("ca", ""), ("other-ca", "other-")):
        openssl("req", "-x509", *KEY, "-days", 30, "-subj", "/CN=ads-interop " + ca, "-keyout", d / (ca + ".key"), "-out", d / (ca + ".pem"))
        for name, addresses in names.items():
            path = d / (prefix + name)
            path.with_suffix(".ext").write_text("subjectAltName=%s\n" % ",".join("IP:" + a for a in addresses))
            openssl("req", *KEY, "-subj", "/CN=" + name, "-keyout", path.with_suffix(".key"), "-out", path.with_suffix(".csr"))
            openssl("x509", "-req", "-in", path.with_suffix(".csr"), "-CA", d / (ca + ".pem"), "-CAkey", d / (ca + ".key"), "-CAcreateserial",
                    "-days", 30, "-extfile", path.with_suffix(".ext"), "-out", path.with_suffix(".crt"))
            path.with_suffix(".pem").write_text(path.with_suffix(".crt").read_text() + path.with_suffix(".key").read_text())
            for suffix in (".ext", ".csr", ".key", ".crt"):
                path.with_suffix(suffix).unlink()
        (d / (ca + ".key")).unlink()
    for path in d.iterdir():
        path.chmod(0o644)
    d.chmod(0o755)


def main(argv):
    if len(argv) < 2 or not all("=" in a for a in argv[1:]):
        print(__doc__, file=sys.stderr)
        return 2
    make(argv[0], {n: a.split(",") for n, _, a in (w.partition("=") for w in argv[1:])})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
