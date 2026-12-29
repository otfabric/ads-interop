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
| `aioads` | aioads (Python), 0.1.0 | client, over TCP and MQTT |
| `beckhoff-dotnet-mqtt` | Beckhoff's .NET packages, 7.0.172, the last with ADS over MQTT | server, client, over MQTT only |

**Release:** [v0.14.0](https://github.com/otfabric/ads-interop/releases/tag/v0.14.0), with container contract 1.12.

It serves [go-ads](https://github.com/otfabric/go-ads) and [adsctl](https://github.com/otfabric/adsctl), but depends on neither, and any other ADS implementation can use it ([REQUIREMENTS.md](REQUIREMENTS.md)).

## Use

You need Docker. The images are public, for linux/amd64 and linux/arm64:

```bash
export VERSION=v0.14.0
docker compose run --rm client state
docker compose run --rm client read --symbol Main.int1 --length 2
CLIENT=ads-rs docker compose run --rm client symbols
docker compose down
```

`SERVER` chooses another server than `beckhoff-dotnet`, such as `ads-async`.

To build them from this checkout instead, with GNU make and Python 3, leave `VERSION` unset and run `make images` first.

### Pin the images

A test suite pulls by digest. The tag of a release is never replaced, but only a digest proves which image ran. These are the digests of v0.14.0, each of an index with both architectures:

| Image | Digest |
|---|---|
| `ghcr.io/otfabric/ads-interop-beckhoff-dotnet:v0.14.0` | `sha256:0fe9c04d2c111d17ce95526b95f826305242196fd5c4d5b760d8ef209de5a7b5` |
| `ghcr.io/otfabric/ads-interop-adslib:v0.14.0` | `sha256:7118e9ee0447a02a3271c3f0ab3cbae21ecb0481661f7245d0811e0e9346db9a` |
| `ghcr.io/otfabric/ads-interop-ads-rs:v0.14.0` | `sha256:7180a52633e22d9caa31c6b83d8ded61597c15ddd24dd2c1477dd3a8bc9018ba` |
| `ghcr.io/otfabric/ads-interop-ads-client:v0.14.0` | `sha256:37425f6057b8cd74c4fb9acf055145e8108ad4d04fc8955430134e174ecf461e` |
| `ghcr.io/otfabric/ads-interop-ads-async:v0.14.0` | `sha256:41cce50dd986235d98dc69768dd97813ca6a96b1ce63f9a7458bb5d19e9adc60` |
| `ghcr.io/otfabric/ads-interop-plc4x:v0.14.0` | `sha256:80f32c8c524d250f19e33c2e58e1f14d5300ecd82477bf730c1388d512f648df` |
| `ghcr.io/otfabric/ads-interop-pyads:v0.14.0` | `sha256:f20fc4509f5448aa87b86f0861da11598c842856457ad355f356cd85446f35b4` |
| `ghcr.io/otfabric/ads-interop-beckhoff-dotnet-mqtt:v0.14.0` | `sha256:c743705786868c39bb0537d76e438ad861b53056552817742c5273bbee6870b6` |
| `ghcr.io/otfabric/ads-interop-aioads:v0.14.0` | `sha256:83045b852b182437e38c6d884cb6ee0a7e1d8b17fb9426a79606a0c140958809` |

```bash
docker pull ghcr.io/otfabric/ads-interop-adslib@sha256:38c85e1b4ba28ed8f26d5edd3cd86a728d38ea119e479b2d8521133bf6b5fc90
```

The notes of every [release](https://github.com/otfabric/ads-interop/releases) have its digests, and its `manifest.json` has them for scripts, with the upstream versions. When you move to another release, replace the digests together.

Never point a client at a real device: see [SECURITY.md](SECURITY.md).

## OT Fabric's own stack

`ghcr.io/otfabric/ads-interop-otfabric` is [go-ads](https://github.com/otfabric/go-ads) behind the same contract, client and server, so you can test your stack against ours the way we test ours against yours. Despite the name it shares with the reference images, it is **not an independent implementation** and not part of a release of this repository: its tags are go-ads versions, it is not in `manifest.json`, and no result with it is in the tables below or in the [functionality matrix](docs/FUNCTIONALITY.md). See [own/go-ads/README.md](own/go-ads/README.md).

## Results

`make matrix` runs every case of [tests/](tests) for every client against every server. CI runs the same matrix on both architectures for every change, and compares each outcome with the recorded one. The numbers for each pair are in [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md#results).

<!-- generated: results -->

`make matrix` has 312 cases for each of the 32 pairs of a client and a server. Passes and known differences, by server:

| Client | beckhoff-dotnet | ads-rs | ads-async | pyads |
|---|---|---|---|---|
| beckhoff-dotnet | 272, 0 = | 18, 4 | 5, 103 | 92, 11 |
| adslib | 126, 80 | 16, 0 | 74, 55 | 88, 9 |
| ads-rs | 122, 4 | 28, 1 = | 74, 11 | 92, 11 |
| ads-client | 254, 9 | 16, 3 | 75, 56 | 92, 11 |
| ads-async | 172, 35 | 5, 3 | 103, 23 = | 84, 7 |
| plc4x | 104, 81 | 15, 3 | 75, 56 | 92, 11 |
| pyads | 188, 27 | 17, 3 | 117, 14 | 93, 10 |
| aioads | 136, 17 | 9, 3 | 64, 44 | 9, 58 |

`=` marks a pair with the same protocol engine on both sides: it shows that the engine agrees with itself.

| | Cases | Passed | Documented difference | Unsupported | Not tested | Failed | Infrastructure error |
|---|---:|---:|---:|---:|---:|---:|---:|
| `make matrix` | 9984 | 2727 | 763 | 3200 | 3294 | 0 | 0 |
| Share | 100.00 % | 27.31 % | 7.64 % | 32.05 % | 32.99 % | 0.00 % | 0.00 % |

3490 cases were exercised, and 78.14 % of them passed without a documented difference.

<!-- /generated -->

The other cases are not offered by the client or the server. A known difference is between two references, and never counts as a pass. No TwinCAT runtime or Beckhoff device was tested.

Three things are counted, each by its own rule, and never added up:

<!-- generated: measurements -->

| Measurement | Counting rule | `make matrix` |
|---|---|---|
| Interoperability test results | Every executed adapter pairing | 32 pairs of 8 client adapters and 4 server adapters, 312 cases each |
| Independent protocol engines | Each distinct engine once per role | 7 client engines, 4 server engines |
| Independent verification | Pairings between genuinely different protocol engines | 25 pairs of engines, in 29 of the adapter pairs; 3 adapter pairs have the same engine on both sides |

One engine behind several adapters: Beckhoff AdsLib (clients: adslib, pyads).

The same engine on both sides: ads-async > ads-async, ads-rs > ads-rs, beckhoff-dotnet > beckhoff-dotnet.

<!-- /generated -->

The protocol engine of each adapter, for each role, is in [versions.yaml](versions.yaml). A pair with the same engine on both sides is no independent evidence: beckhoff-dotnet, ads-rs and ads-async with themselves. The client of pyads is a binding of AdsLib, so pyads and adslib are one client engine and no two witnesses; the server of pyads is an engine of its own. Wrappers, language bindings and versions of a library that share an engine are all run, and every one of their results is kept: they are valuable compatibility evidence, because a binding or a version can fail where the engine does not. They count once where independent verification is counted.

- [docs/FUNCTIONALITY.md](docs/FUNCTIONALITY.md): the features of ADS, which library has them, which were checked by independent implementations, and what go-ads and adsctl lack against all of them.
- [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md): the sum commands, UDP, files, notification times, and every known difference.
- [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md#secure-ads): Secure ADS, with Beckhoff's .NET router and AdsLib.
- [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md#ads-over-mqtt): ADS over MQTT, with Beckhoff's .NET packages and aioads.
- [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md): some of the cases are about a contract of go-ads, with a program that is written here.

## Test

```bash
make check      # versions, fixtures, scripts, generated pages; no Docker
make smoke      # the container contract, for every adapter and each of its transports
make matrix     # every client against every server
make secure     # Secure ADS, for the adapters that have it
make mqtt       # ADS over MQTT, for the adapters that have it
```

The results are in `reports/<suite>/results.json`. A release has those of both architectures as `<suite>-<arch>.json`, with a summary in `results.md`; without them, or with a failed or missing test, nothing is released (`scripts/release-results.py`). With the Python package `jsonschema`, every document is checked against its schema. [TESTING.md](TESTING.md) has what each run needs, its switches, and how a release judges the results.

## Documentation

[REQUIREMENTS.md](REQUIREMENTS.md) · [TESTING.md](TESTING.md) · [docs/CONTAINER_CONTRACT.md](docs/CONTAINER_CONTRACT.md) · [docs/CAPABILITIES.md](docs/CAPABILITIES.md) · [docs/FUNCTIONALITY.md](docs/FUNCTIONALITY.md) · [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) · [docs/FIXTURES.md](docs/FIXTURES.md) · [docs/TRANSACTIONS.md](docs/TRANSACTIONS.md) · [docs/ROADMAP.md](docs/ROADMAP.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) · [RELEASE.md](RELEASE.md)

## License

[MIT](LICENSE); bundled implementations keep their own licences. This project is not affiliated with or endorsed by Beckhoff. Beckhoff and TwinCAT are trademarks of Beckhoff Automation.
