# ads-interop

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Independent implementations of ADS, the protocol of Beckhoff TwinCAT devices, in containers behind one command-line contract, for interoperability tests.

| Adapter | Implementation | Roles |
|---|---|---|
| `beckhoff-dotnet` | Beckhoff's .NET packages, 8.0.123 | server, client |
| `adslib` | Beckhoff's AdsLib (C++), v113.0.33 | client |
| `ads-rs` | the ads crate (Rust), 0.4.4 | server for sum commands and UDP, client |
| `ads-client` | ads-client (Node.js), 2.2.0 | client |
| `ads-async` | ads-async (Python, SLAC), 0.3.1 | server, client for UDP |

**Release:** [v0.3.0](https://github.com/otfabric/ads-interop/releases/tag/v0.3.0), with container contract 1.2.

It serves [go-ads](https://github.com/otfabric/go-ads) and [adsctl](https://github.com/otfabric/adsctl), but depends on neither, and any other ADS implementation can use it ([REQUIREMENTS.md](REQUIREMENTS.md)).

## Use

You need Docker. The images are public, for linux/amd64 and linux/arm64:

```bash
export VERSION=v0.3.0
docker compose run --rm client state
docker compose run --rm client read --symbol Main.int1 --length 2
CLIENT=ads-rs docker compose run --rm client symbols
docker compose down
```

`SERVER` chooses another server than `beckhoff-dotnet`, such as `ads-async`.

To build them from this checkout instead, with GNU make and Python 3, leave `VERSION` unset and run `make images` first.

### Pin the images

A tag can move, a digest cannot: a test suite pulls by digest. These are the digests of v0.3.0, each of an index with both architectures:

| Image | Digest |
|---|---|
| `ghcr.io/otfabric/ads-interop-beckhoff-dotnet:v0.3.0` | `sha256:913f85e36896e7d221c0adb4059b8f5455677791d0cd876e4dd083ee08b7d730` |
| `ghcr.io/otfabric/ads-interop-adslib:v0.3.0` | `sha256:8ef2ea01b15173a35b4f92ab082aa03e09a00b12195070b3c418e154d3b5dd32` |
| `ghcr.io/otfabric/ads-interop-ads-rs:v0.3.0` | `sha256:4b1302bb93d030e49be38943a7e8a433a1711f46df25ed03aabcafecf3b89395` |
| `ghcr.io/otfabric/ads-interop-ads-client:v0.3.0` | `sha256:daf192e53cbce63aa2795172c6313bdb84ea70f18d9120a360ed3af10b9dfb46` |
| `ghcr.io/otfabric/ads-interop-ads-async:v0.3.0` | `sha256:c4441ab5c5356b56d5f620057fd22455b7b212798bd96b138cbceaa02fcbe155` |

```bash
docker pull ghcr.io/otfabric/ads-interop-adslib@sha256:8ef2ea01b15173a35b4f92ab082aa03e09a00b12195070b3c418e154d3b5dd32
```

The notes of every [release](https://github.com/otfabric/ads-interop/releases) have its digests, and its `manifest.json` has them for scripts, with the upstream versions. When you move to another release, replace the digests together.

Never point a client at a real device: see [SECURITY.md](SECURITY.md).

## Results

`make matrix` runs 62 cases for every client against every server. CI runs the same matrix on both architectures for every change.

| Server | Client | Pass | Not offered by one of them | Known difference |
|---|---|---|---|---|
| `beckhoff-dotnet` | `beckhoff-dotnet` | 50 | 12 | 0 |
| | `adslib` | 33 | 28 | 1 |
| | `ads-rs` | 33 | 28 | 1 |
| | `ads-client` | 50 | 12 | 0 |
| `ads-async` | `beckhoff-dotnet` | 5 | 31 | 26 |
| | `adslib` | 29 | 33 | 0 |
| | `ads-rs` | 29 | 31 | 2 |
| | `ads-client` | 30 | 31 | 1 |
| `ads-rs` | `beckhoff-dotnet` | 13 | 47 | 2 |
| | `adslib` | 9 | 53 | 0 |
| | `ads-rs` | 18 | 44 | 0 |
| | `ads-client` | 13 | 47 | 2 |
| | `ads-async` | 2 | 59 | 1 |

A known difference is between two references, and never counts as a pass. No TwinCAT runtime or Beckhoff device was tested. [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) has the details, and says which sum commands and UDP operations are checked by independent implementations.

## Test

```bash
make check      # versions, fixtures, scripts
make smoke      # the container contract, for every adapter
make matrix     # every client against every server
```

The results are in `reports/<suite>/results.json`. With the Python package `jsonschema`, every document is checked against its schema.

## Documentation

[REQUIREMENTS.md](REQUIREMENTS.md) · [docs/CONTAINER_CONTRACT.md](docs/CONTAINER_CONTRACT.md) · [docs/CAPABILITIES.md](docs/CAPABILITIES.md) · [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) · [docs/FIXTURES.md](docs/FIXTURES.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) · [RELEASE.md](RELEASE.md)

## License

[MIT](LICENSE); bundled implementations keep their own licences. This project is not affiliated with or endorsed by Beckhoff. Beckhoff and TwinCAT are trademarks of Beckhoff Automation.
