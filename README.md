# ads-interop

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![CI Status](https://github.com/otfabric/ads-interop/actions/workflows/ci.yml/badge.svg)](https://github.com/otfabric/ads-interop/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/otfabric/ads-interop?label=release)](https://github.com/otfabric/ads-interop/releases)

Independent implementations of ADS, the protocol of Beckhoff TwinCAT devices, in containers behind one command-line contract, for interoperability tests.

| Adapter | Implementation | Roles |
|---|---|---|
| `beckhoff-dotnet` | Beckhoff's .NET packages, 8.0.123 | server, client |
| `adslib` | Beckhoff's AdsLib (C++), v113.0.33 | client |
| `ads-rs` | the ads crate (Rust), 0.4.4 | server for sum commands and UDP, client |
| `ads-client` | ads-client (Node.js), 2.2.0 | client |
| `ads-async` | ads-async (Python, SLAC), 0.3.1 | server, client for UDP |

**Release:** [v0.4.0](https://github.com/otfabric/ads-interop/releases/tag/v0.4.0), with container contract 1.3.

It serves [go-ads](https://github.com/otfabric/go-ads) and [adsctl](https://github.com/otfabric/adsctl), but depends on neither, and any other ADS implementation can use it ([REQUIREMENTS.md](REQUIREMENTS.md)).

## Use

You need Docker. The images are public, for linux/amd64 and linux/arm64:

```bash
export VERSION=v0.4.0
docker compose run --rm client state
docker compose run --rm client read --symbol Main.int1 --length 2
CLIENT=ads-rs docker compose run --rm client symbols
docker compose down
```

`SERVER` chooses another server than `beckhoff-dotnet`, such as `ads-async`.

To build them from this checkout instead, with GNU make and Python 3, leave `VERSION` unset and run `make images` first.

### Pin the images

A tag can move, a digest cannot: a test suite pulls by digest. These are the digests of v0.4.0, each of an index with both architectures:

| Image | Digest |
|---|---|
| `ghcr.io/otfabric/ads-interop-beckhoff-dotnet:v0.4.0` | `sha256:6b8b25ffb129f680fdfb12606314846bedec813f66c90fe08f4a7723d48fd1d7` |
| `ghcr.io/otfabric/ads-interop-adslib:v0.4.0` | `sha256:1cfd76cfd9964dd9b14f667a8c8ca9ad7d6f96a743c1dc84e2b39299eed36c5b` |
| `ghcr.io/otfabric/ads-interop-ads-rs:v0.4.0` | `sha256:f72faec621a8a725ebd1643708a2f9d6cf9044edcdadead6cebb3df8279c4aaa` |
| `ghcr.io/otfabric/ads-interop-ads-client:v0.4.0` | `sha256:e2ff107db36872682dcb40277c69b383260945542cf3b561228964f03d9ac16a` |
| `ghcr.io/otfabric/ads-interop-ads-async:v0.4.0` | `sha256:4c62d66409c10be6a9baab89562c8a0773d1720daab66d15b7bb3aac820ec7d3` |

```bash
docker pull ghcr.io/otfabric/ads-interop-adslib@sha256:1cfd76cfd9964dd9b14f667a8c8ca9ad7d6f96a743c1dc84e2b39299eed36c5b
```

The notes of every [release](https://github.com/otfabric/ads-interop/releases) have its digests, and its `manifest.json` has them for scripts, with the upstream versions. When you move to another release, replace the digests together.

Never point a client at a real device: see [SECURITY.md](SECURITY.md).

## Results

`make matrix` runs 86 cases for every client against every server. CI runs the same matrix on both architectures for every change.

| Server | Client | Pass | Not offered by one of them | Known difference |
|---|---|---|---|---|
| `beckhoff-dotnet` | `beckhoff-dotnet` | 74 | 12 | 0 |
| | `adslib` | 33 | 52 | 1 |
| | `ads-rs` | 33 | 52 | 1 |
| | `ads-client` | 74 | 12 | 0 |
| `ads-async` | `beckhoff-dotnet` | 5 | 55 | 26 |
| | `adslib` | 29 | 57 | 0 |
| | `ads-rs` | 29 | 55 | 2 |
| | `ads-client` | 30 | 55 | 1 |
| `ads-rs` | `beckhoff-dotnet` | 13 | 71 | 2 |
| | `adslib` | 9 | 77 | 0 |
| | `ads-rs` | 18 | 68 | 0 |
| | `ads-client` | 13 | 71 | 2 |
| | `ads-async` | 2 | 83 | 1 |

The 16 cases for transactions are about a contract of go-ads, with a program that is written here: see [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md).

A known difference is between two references, and never counts as a pass. No TwinCAT runtime or Beckhoff device was tested. [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) has the details, and says which sum commands and UDP operations are checked by independent implementations.

## Test

```bash
make check      # versions, fixtures, scripts
make smoke      # the container contract, for every adapter
make matrix     # every client against every server
```

The results are in `reports/<suite>/results.json`. With the Python package `jsonschema`, every document is checked against its schema.

## Documentation

[REQUIREMENTS.md](REQUIREMENTS.md) · [docs/CONTAINER_CONTRACT.md](docs/CONTAINER_CONTRACT.md) · [docs/CAPABILITIES.md](docs/CAPABILITIES.md) · [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) · [docs/FIXTURES.md](docs/FIXTURES.md) · [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) · [RELEASE.md](RELEASE.md)

## License

[MIT](LICENSE); bundled implementations keep their own licences. This project is not affiliated with or endorsed by Beckhoff. Beckhoff and TwinCAT are trademarks of Beckhoff Automation.
