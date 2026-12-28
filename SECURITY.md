# Security policy

## Reporting a vulnerability

Do not open a public issue. Report it in a [private advisory](https://github.com/otfabric/ads-interop/security/advisories/new) or to **security@otfabric.io**, with a description, the steps to reproduce it and the affected version.

## Supported versions

| Version | Supported |
|---|---|
| Latest release | Yes |
| Older releases | No |

A fix is a new release with new image digests: an image that was published is not replaced.

Vulnerabilities in a bundled implementation belong with its own project; tell us too, so that the pin can move.

`ghcr.io/otfabric/ads-interop-otfabric` is OT Fabric's own stack and not an image of a release here. A vulnerability in it is one of go-ads: report it [there](https://github.com/otfabric/go-ads/security/advisories/new). Its tags are rebuilt in place ([own/go-ads/README.md](own/go-ads/README.md)).

## What is in the repository

No key and no certificate: `scripts/certificates.py` makes them for each run, and no image has one. The one password, `1` for the user `Administrator`, is that of the test devices, in clear in [docs/CONTAINER_CONTRACT.md](docs/CONTAINER_CONTRACT.md). Upstream sources and base images are pinned by version, hash and digest ([versions.yaml](versions.yaml)); the packages of a distribution that a build installs are those of the pinned base image's release, not pinned one by one. The images run as user 10001 with a read-only root file system.

## These are test fixtures

The images are unauthenticated, unencrypted ADS devices, and clients that write to whatever they are pointed at. Never attach a server to a production network, and never point a client at a real device.
