#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compares the upstream pin of one adapter with the latest upstream release.

    scripts/latest-upstream.py <adapter>

Prints key=value lines (the format of $GITHUB_OUTPUT):

    pin=<version in the adapter Dockerfile>
    latest=<latest stable upstream release>
    latest_sha=<its commit, for an adapter that is pinned by commit>
    update=yes|no
    source=<where the latest release was looked up>

Nothing is modified. Pre-releases are never "latest".
"""

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENT = "ads-interop latest-upstream (https://github.com/otfabric/ads-interop)"


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/json, */*"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode()


def key(version):
    """Sort key of a stable version; None for anything else (pre-releases)."""
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)", version)
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def commit(text):
    """A commit as git names it in full, or nothing. What a registry or a remote repository says goes into a command
    of a workflow: only forty hexadecimal digits get there."""
    return text if re.fullmatch(r"[0-9a-f]{40}", text or "") else ""


def newest(versions):
    stable = [v for v in versions if key(v) is not None]
    if not stable:
        raise SystemExit("no stable release found upstream")
    return max(stable, key=key)


def git_tags(repository):
    """Tags of repository as {tag: commit}; an annotated tag gives its commit."""
    out = subprocess.check_output(["git", "ls-remote", "--tags", repository], text=True)
    commits = {}
    for line in out.splitlines():
        sha, ref = line.split()
        tag = ref.removeprefix("refs/tags/")
        if tag.endswith("^{}"):
            commits[tag[:-3]] = sha
        else:
            commits.setdefault(tag, sha)
    return commits


def beckhoff_dotnet():
    index = json.loads(fetch("https://api.nuget.org/v3-flatcontainer/beckhoff.twincat.ads.symbolicserver/index.json"))
    return newest(index["versions"]), "", "nuget.org"


def beckhoff_dotnet_mqtt():
    index = json.loads(fetch("https://api.nuget.org/v3-flatcontainer/beckhoff.twincat.ads.adsovermqtt/index.json"))
    return newest(index["versions"]), "", "nuget.org"


def adslib():
    tags = git_tags("https://github.com/Beckhoff/ADS.git")
    latest = newest(tags)
    return latest, tags[latest], "git tags of Beckhoff/ADS"


def ads_rs():
    crate = json.loads(fetch("https://crates.io/api/v1/crates/ads"))
    return newest(v["num"] for v in crate["versions"] if not v.get("yanked")), "", "crates.io"


def ads_client():
    package = json.loads(fetch("https://registry.npmjs.org/ads-client"))
    return newest(v for v, meta in package["versions"].items() if not meta.get("deprecated")), "", "npm"


def ads_async():
    package = json.loads(fetch("https://pypi.org/pypi/ads-async/json"))
    return newest(v for v, files in package["releases"].items() if files and not all(f["yanked"] for f in files)), "", "PyPI"


def plc4x():
    metadata = fetch("https://repo.maven.apache.org/maven2/org/apache/plc4x/plc4j-driver-ads/maven-metadata.xml")
    latest = newest(re.findall(r"<version>([^<]+)</version>", metadata))
    tags = git_tags("https://github.com/apache/plc4x.git")
    return latest, tags.get(f"v{latest}", ""), "Maven Central"


def pyads():
    package = json.loads(fetch("https://pypi.org/pypi/pyads/json"))
    return newest(v for v, files in package["releases"].items() if files and not all(f["yanked"] for f in files)), "", "PyPI"


def aioads():
    package = json.loads(fetch("https://pypi.org/pypi/aioads/json"))
    return newest(v for v, files in package["releases"].items() if files and not all(f["yanked"] for f in files)), "", "PyPI"


RESOLVERS = {
    "beckhoff-dotnet": beckhoff_dotnet,
    "adslib": adslib,
    "ads-rs": ads_rs,
    "ads-client": ads_client,
    "ads-async": ads_async,
    "plc4x": plc4x,
    "pyads": pyads,
    "beckhoff-dotnet-mqtt": beckhoff_dotnet_mqtt,
    "aioads": aioads,
}


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in RESOLVERS:
        raise SystemExit(f"usage: latest-upstream.py {'|'.join(RESOLVERS)}")
    adapter = sys.argv[1]
    dockerfile = (ROOT / "adapters" / adapter / "Dockerfile").read_text()
    match = re.search(r"^ARG UPSTREAM_VERSION=(.+)$", dockerfile, re.M)
    if not match:
        raise SystemExit(f"adapters/{adapter}/Dockerfile has no ARG UPSTREAM_VERSION=<pin>")
    pin = match.group(1).strip()
    latest, latest_sha, source = RESOLVERS[adapter]()
    print(f"pin={pin}")
    print(f"latest={latest}")
    if key(latest) is None:  # newest gives nothing else; this line is the one that says so where it is printed
        raise SystemExit("the latest release is no stable version")
    print(f"latest_sha={commit(latest_sha)}")
    # A commit after a release, as git describes it, is replaced by the next release.
    base = re.sub(r"-\d+-g[0-9a-f]+$", "", pin)
    print(f"update={'yes' if key(latest) != key(base) else 'no'}")
    print(f"source={source}")


if __name__ == "__main__":
    main()
