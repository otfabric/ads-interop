# ads-interop

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Independent implementations of ADS, the protocol of Beckhoff TwinCAT devices, in containers behind one command-line contract, for interoperability tests.

| Adapter | Implementation | Roles |
|---|---|---|
| `beckhoff-dotnet` | Beckhoff's .NET packages, 8.0.123 | server, client |
| `adslib` | Beckhoff's AdsLib (C++), v113.0.33 | client |
| `ads-rs` | the ads crate (Rust), 0.4.4 | server for sum commands, client |
| `ads-client` | ads-client (Node.js), 2.2.0 | client |
| `ads-async` | ads-async (Python, SLAC), 0.3.1 | server |

**Release:** [v0.1.0](https://github.com/otfabric/ads-interop/releases/tag/v0.1.0), with container contract 1.0. It has no `ads-async` image and no server in `ads-rs`: those, and contract 1.1, come with v0.2.0.

It serves [go-ads](https://github.com/otfabric/go-ads) and [adsctl](https://github.com/otfabric/adsctl), but depends on neither, and any other ADS implementation can use it ([REQUIREMENTS.md](REQUIREMENTS.md)).

## Use

You need Docker. The images are public, for linux/amd64 and linux/arm64:

```bash
export VERSION=v0.1.0
docker compose run --rm client state
docker compose run --rm client read --symbol Main.int1 --length 2
CLIENT=ads-rs docker compose run --rm client symbols
docker compose down
```

`SERVER` chooses another server than `beckhoff-dotnet`, such as `ads-async`.

To build them from this checkout instead, with GNU make and Python 3, leave `VERSION` unset and run `make images` first.

### Pin the images

A tag can move, a digest cannot: a test suite pulls by digest. These are the digests of v0.1.0, each of an index with both architectures:

| Image | Digest |
|---|---|
| `ghcr.io/otfabric/ads-interop-beckhoff-dotnet:v0.1.0` | `sha256:f0aa2e18f10f674e6ba5c52b2cb7c71f932ffa1531fcbad922d231f683d6e170` |
| `ghcr.io/otfabric/ads-interop-adslib:v0.1.0` | `sha256:c8faade2d3914163ca4caf7dd11f949a737497a54c15982d5c64877cc657455e` |
| `ghcr.io/otfabric/ads-interop-ads-rs:v0.1.0` | `sha256:f5ad9078d460bb2d8a4c67ef5b8204238adfb76cdb819e472ff9f729a2be9afc` |
| `ghcr.io/otfabric/ads-interop-ads-client:v0.1.0` | `sha256:24e754fcfffef0655510fa3bfd9cabe6298490cb290efc2f66bc89d2d12824bc` |

```bash
docker pull ghcr.io/otfabric/ads-interop-adslib@sha256:c8faade2d3914163ca4caf7dd11f949a737497a54c15982d5c64877cc657455e
```

The notes of every [release](https://github.com/otfabric/ads-interop/releases) have its digests, and its `manifest.json` has them for scripts, with the upstream versions. When you move to another release, replace the digests together.

Never point a client at a real device: see [SECURITY.md](SECURITY.md).

## Results

`make matrix` runs 59 cases for every client against every server. CI runs the same matrix on both architectures for every change.

| Server | Client | Pass | Not offered by one of them | Known difference |
|---|---|---|---|---|
| `beckhoff-dotnet` | `beckhoff-dotnet` | 50 | 9 | 0 |
| | `adslib` | 33 | 25 | 1 |
| | `ads-rs` | 33 | 25 | 1 |
| | `ads-client` | 50 | 9 | 0 |
| `ads-async` | `beckhoff-dotnet` | 5 | 28 | 26 |
| | `adslib` | 29 | 30 | 0 |
| | `ads-rs` | 29 | 28 | 2 |
| | `ads-client` | 30 | 28 | 1 |
| `ads-rs` | `beckhoff-dotnet` | 13 | 44 | 2 |
| | `adslib` | 6 | 53 | 0 |
| | `ads-rs` | 15 | 44 | 0 |
| | `ads-client` | 13 | 44 | 2 |

A known difference is between two references, and never counts as a pass. No TwinCAT runtime or Beckhoff device was tested. [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) has the details, and says which sum commands are checked by independent implementations.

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
