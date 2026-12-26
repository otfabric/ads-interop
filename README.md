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
| `ads-async` | ads-async (Python, SLAC), 0.3.1 | server, client |
| `plc4x` | Apache PLC4X (Java), 1.0.0 | client |
| `pyads` | pyads (Python), 3.6.0 | server; client on AdsLib |

**Release:** [v0.5.0](https://github.com/otfabric/ads-interop/releases/tag/v0.5.0), with container contract 1.4. `plc4x`, `pyads` and contract 1.5 are on `main` and come with v0.6.0.

It serves [go-ads](https://github.com/otfabric/go-ads) and [adsctl](https://github.com/otfabric/adsctl), but depends on neither, and any other ADS implementation can use it ([REQUIREMENTS.md](REQUIREMENTS.md)).

## Use

You need Docker. The images are public, for linux/amd64 and linux/arm64:

```bash
export VERSION=v0.5.0
docker compose run --rm client state
docker compose run --rm client read --symbol Main.int1 --length 2
CLIENT=ads-rs docker compose run --rm client symbols
docker compose down
```

`SERVER` chooses another server than `beckhoff-dotnet`, such as `ads-async`.

To build them from this checkout instead, with GNU make and Python 3, leave `VERSION` unset and run `make images` first.

### Pin the images

A tag can move, a digest cannot: a test suite pulls by digest. These are the digests of v0.5.0, each of an index with both architectures:

| Image | Digest |
|---|---|
| `ghcr.io/otfabric/ads-interop-beckhoff-dotnet:v0.5.0` | `sha256:280912580f4d3e80d95a3b1a8a4b5a6c7714e97452128a2fcb7c21b12bc4ae01` |
| `ghcr.io/otfabric/ads-interop-adslib:v0.5.0` | `sha256:7b3c479caddee6fb5152956897f1511704b844ad07cb77f4164a5cff6369ac93` |
| `ghcr.io/otfabric/ads-interop-ads-rs:v0.5.0` | `sha256:b872205b03ba392de7c5953292d15c1c3646ad616338f76e7e7c276811bc4d81` |
| `ghcr.io/otfabric/ads-interop-ads-client:v0.5.0` | `sha256:304ac346fae2055a601bd1558967f5d758d6fc72fd607b315dfd3bc4ea206827` |
| `ghcr.io/otfabric/ads-interop-ads-async:v0.5.0` | `sha256:3b5494613111dc4b2c94b2c80422cd17041a424af61a60f75e3815589552580a` |

```bash
docker pull ghcr.io/otfabric/ads-interop-adslib@sha256:7b3c479caddee6fb5152956897f1511704b844ad07cb77f4164a5cff6369ac93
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

- [docs/FUNCTIONALITY.md](docs/FUNCTIONALITY.md): 167 features of ADS, which library has them, and which were checked by independent implementations.
- [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md): the sum commands, UDP, files, notification times, and every known difference.
- [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md): 16 of the cases are about a contract of go-ads, with a program that is written here.

## Test

```bash
make check      # versions, fixtures, scripts
make smoke      # the container contract, for every adapter
make matrix     # every client against every server
```

The results are in `reports/<suite>/results.json`. With the Python package `jsonschema`, every document is checked against its schema.

## Documentation

[REQUIREMENTS.md](REQUIREMENTS.md) · [docs/CONTAINER_CONTRACT.md](docs/CONTAINER_CONTRACT.md) · [docs/CAPABILITIES.md](docs/CAPABILITIES.md) · [docs/FUNCTIONALITY.md](docs/FUNCTIONALITY.md) · [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) · [docs/FIXTURES.md](docs/FIXTURES.md) · [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) · [RELEASE.md](RELEASE.md)

## License

[MIT](LICENSE); bundled implementations keep their own licences. This project is not affiliated with or endorsed by Beckhoff. Beckhoff and TwinCAT are trademarks of Beckhoff Automation.
