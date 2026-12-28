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

**Release:** [v0.11.0](https://github.com/otfabric/ads-interop/releases/tag/v0.11.0), with container contract 1.10.

It serves [go-ads](https://github.com/otfabric/go-ads) and [adsctl](https://github.com/otfabric/adsctl), but depends on neither, and any other ADS implementation can use it ([REQUIREMENTS.md](REQUIREMENTS.md)).

## Use

You need Docker. The images are public, for linux/amd64 and linux/arm64:

```bash
export VERSION=v0.11.0
docker compose run --rm client state
docker compose run --rm client read --symbol Main.int1 --length 2
CLIENT=ads-rs docker compose run --rm client symbols
docker compose down
```

`SERVER` chooses another server than `beckhoff-dotnet`, such as `ads-async`.

To build them from this checkout instead, with GNU make and Python 3, leave `VERSION` unset and run `make images` first.

### Pin the images

A tag can move, a digest cannot: a test suite pulls by digest. These are the digests of v0.11.0, each of an index with both architectures:

| Image | Digest |
|---|---|
| `ghcr.io/otfabric/ads-interop-beckhoff-dotnet:v0.11.0` | `sha256:5b257f77b7ef6eebfbe873c2bdfc89169a37d8abcfbe189a339df65e2c6bf079` |
| `ghcr.io/otfabric/ads-interop-adslib:v0.11.0` | `sha256:6ada666bc9cd4b42a37c3b297a3fda3943de7990bb1347d51a0dd3c8c0b9af34` |
| `ghcr.io/otfabric/ads-interop-ads-rs:v0.11.0` | `sha256:443fefe0f4b683b4aba7581b9d9c5ad64e2aa43f84f0b1be439e909fbdc8ebd9` |
| `ghcr.io/otfabric/ads-interop-ads-client:v0.11.0` | `sha256:08ec2b46d329d26b9f56dcf2b29bcada46c8d4630d7ed86118c90cb3972e4e04` |
| `ghcr.io/otfabric/ads-interop-ads-async:v0.11.0` | `sha256:a12580e7036b38d362d8d0e74d1d09a7fecca98b5ab81083feb311a1efc93681` |
| `ghcr.io/otfabric/ads-interop-plc4x:v0.11.0` | `sha256:0dd9efc6ed201b9f49fd211ab10858ea709976050ea42b4bc81c4774cc706384` |
| `ghcr.io/otfabric/ads-interop-pyads:v0.11.0` | `sha256:06476ae9f52420a22b4698060d046c0664b6ddcee7fe53f5babb5bec7a8fa42a` |

```bash
docker pull ghcr.io/otfabric/ads-interop-adslib@sha256:6ada666bc9cd4b42a37c3b297a3fda3943de7990bb1347d51a0dd3c8c0b9af34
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
- [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md#ads-over-mqtt): ADS over MQTT, with Beckhoff's .NET packages and aioads.
- [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md): 16 of the cases are about a contract of go-ads, with a program that is written here.

## Test

```bash
make check      # versions, fixtures, scripts
make smoke      # the container contract, for every adapter
make matrix     # every client against every server
make secure     # Secure ADS, for the adapters that have it
make mqtt       # ADS over MQTT, for the adapters that have it
```

The results are in `reports/<suite>/results.json`. A release has those of both architectures as `<suite>-<arch>.json`, with a summary in `results.md`; without them, or with a failed or missing test, nothing is released (`scripts/release-results.py`). With the Python package `jsonschema`, every document is checked against its schema.

## Documentation

[REQUIREMENTS.md](REQUIREMENTS.md) · [docs/CONTAINER_CONTRACT.md](docs/CONTAINER_CONTRACT.md) · [docs/CAPABILITIES.md](docs/CAPABILITIES.md) · [docs/FUNCTIONALITY.md](docs/FUNCTIONALITY.md) · [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) · [docs/FIXTURES.md](docs/FIXTURES.md) · [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) · [RELEASE.md](RELEASE.md)

## License

[MIT](LICENSE); bundled implementations keep their own licences. This project is not affiliated with or endorsed by Beckhoff. Beckhoff and TwinCAT are trademarks of Beckhoff Automation.
