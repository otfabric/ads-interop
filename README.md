# ads-interop

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![CI Status](https://github.com/otfabric/ads-interop/actions/workflows/ci.yml/badge.svg)](https://github.com/otfabric/ads-interop/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/otfabric/ads-interop?label=release)](https://github.com/otfabric/ads-interop/releases)

Independent implementations of ADS, the protocol of Beckhoff TwinCAT devices, in containers behind one command-line contract, for interoperability tests.

| Adapter | Implementation | Roles |
|---|---|---|
| `beckhoff-dotnet` | Beckhoff's .NET packages, 8.0.123 | server, client |
| `adslib` | Beckhoff's AdsLib (C++), 125 commits after v113.0.33 | client |
| `ads-rs` | the ads crate (Rust), 0.4.4 | server for sum commands and UDP, client |
| `ads-client` | ads-client (Node.js), 2.2.0 | client |
| `ads-async` | ads-async (Python, SLAC), 0.3.1 | server, client |
| `plc4x` | Apache PLC4X (Java), 1.0.0 | client |
| `pyads` | pyads (Python), 3.6.0 | server; client on AdsLib |

**Release:** [v0.10.0](https://github.com/otfabric/ads-interop/releases/tag/v0.10.0), with container contract 1.9.

It serves [go-ads](https://github.com/otfabric/go-ads) and [adsctl](https://github.com/otfabric/adsctl), but depends on neither, and any other ADS implementation can use it ([REQUIREMENTS.md](REQUIREMENTS.md)).

## Use

You need Docker. The images are public, for linux/amd64 and linux/arm64:

```bash
export VERSION=v0.10.0
docker compose run --rm client state
docker compose run --rm client read --symbol Main.int1 --length 2
CLIENT=ads-rs docker compose run --rm client symbols
docker compose down
```

`SERVER` chooses another server than `beckhoff-dotnet`, such as `ads-async`.

To build them from this checkout instead, with GNU make and Python 3, leave `VERSION` unset and run `make images` first.

### Pin the images

A tag can move, a digest cannot: a test suite pulls by digest. These are the digests of v0.10.0, each of an index with both architectures:

| Image | Digest |
|---|---|
| `ghcr.io/otfabric/ads-interop-beckhoff-dotnet:v0.10.0` | `sha256:e8aec70e3c64ac8d8f99809b1d33011d8859a0f0c8958d5af0d74f25e0af8353` |
| `ghcr.io/otfabric/ads-interop-adslib:v0.10.0` | `sha256:8b3e66101ec4921c38a5b439d68bb1b29a9bf901b48dcd16602f4e1b06414db8` |
| `ghcr.io/otfabric/ads-interop-ads-rs:v0.10.0` | `sha256:1d8807f7fc11f0c86fc23c5bc3d27fb5b3a2327d28b19ad69944776126ac959c` |
| `ghcr.io/otfabric/ads-interop-ads-client:v0.10.0` | `sha256:9899b9b42ba60d35fe22c9e9fca0c7d278a0dbb3efb59aeee15a380bd9930bac` |
| `ghcr.io/otfabric/ads-interop-ads-async:v0.10.0` | `sha256:f9bdb80f08e39db60b61bdc381d4e32192120f2271271aeb3e1449e3ee6df056` |
| `ghcr.io/otfabric/ads-interop-plc4x:v0.10.0` | `sha256:b865fd830c4b3cfc2d50731fcb4e128ecf10e3447eeb12c08a44a0e11ebb76b0` |
| `ghcr.io/otfabric/ads-interop-pyads:v0.10.0` | `sha256:932c56c702a4b3d083c4eade859276893a5cd63f32ade45cb0a58b844e61fa20` |

```bash
docker pull ghcr.io/otfabric/ads-interop-adslib@sha256:8b3e66101ec4921c38a5b439d68bb1b29a9bf901b48dcd16602f4e1b06414db8
```

The notes of every [release](https://github.com/otfabric/ads-interop/releases) have its digests, and its `manifest.json` has them for scripts, with the upstream versions. When you move to another release, replace the digests together.

Never point a client at a real device: see [SECURITY.md](SECURITY.md).

## Results

`make matrix` runs 291 cases for every client against every server. CI runs the same matrix on both architectures for every change, and compares each outcome with the recorded one. Passes and known differences, by server:

| Client | beckhoff-dotnet | ads-async | pyads | ads-rs |
|---|---|---|---|---|
| beckhoff-dotnet | 269, 0 | 5, 103 | 92, 11 | 18, 4 |
| adslib | 106, 77 | 74, 55 | 89, 8 | 16, 0 |
| ads-rs | 106, 3 | 74, 11 | 92, 11 | 28, 1 |
| ads-client | 252, 9 | 75, 56 | 92, 11 | 16, 3 |
| ads-async | 172, 33 | 103, 23 | 84, 7 | 5, 3 |
| plc4x | 104, 81 | 75, 56 | 92, 11 | 15, 3 |
| pyads | 188, 27 | 117, 14 | 93, 10 | 17, 3 |

The other cases are not offered by the client or the server. A known difference is between two references, and never counts as a pass. No TwinCAT runtime or Beckhoff device was tested.

- [docs/FUNCTIONALITY.md](docs/FUNCTIONALITY.md): 214 features of ADS, which library has them, which were checked by independent implementations, and what go-ads and adsctl lack against all of them.
- [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md): the sum commands, UDP, files, notification times, and every known difference.
- [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md#secure-ads): Secure ADS, with Beckhoff's .NET router and AdsLib.
- [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md): 16 of the cases are about a contract of go-ads, with a program that is written here.

## Test

```bash
make check      # versions, fixtures, scripts
make smoke      # the container contract, for every adapter
make matrix     # every client against every server
make secure     # Secure ADS, for the adapters that have it
```

The results are in `reports/<suite>/results.json`. A release has those of both architectures as `<suite>-<arch>.json`, with a summary in `results.md`; without them, or with a failed or missing test, nothing is released (`scripts/release-results.py`). With the Python package `jsonschema`, every document is checked against its schema.

## Documentation

[REQUIREMENTS.md](REQUIREMENTS.md) · [docs/CONTAINER_CONTRACT.md](docs/CONTAINER_CONTRACT.md) · [docs/CAPABILITIES.md](docs/CAPABILITIES.md) · [docs/FUNCTIONALITY.md](docs/FUNCTIONALITY.md) · [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) · [docs/FIXTURES.md](docs/FIXTURES.md) · [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) · [RELEASE.md](RELEASE.md)

## License

[MIT](LICENSE); bundled implementations keep their own licences. This project is not affiliated with or endorsed by Beckhoff. Beckhoff and TwinCAT are trademarks of Beckhoff Automation.
