# Testing

How this repository is tested, what each run needs, and how a release judges the results. The contract that the tests check is in [docs/CONTAINER_CONTRACT.md](docs/CONTAINER_CONTRACT.md), the cases are the tables of [tests/](tests/), and what the references do differently is in [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md).

## Tiers

| Tier | Command | Needs | What it shows |
|---|---|---|---|
| Checks | `make check` | Python 3.12, `shellcheck`, Go for the unit tests under `own/`; no Docker | `versions.yaml` agrees with the Dockerfiles and lock files, the fixtures are valid, the scripts pass their unit tests, the generated pages and tables are up to date, nothing outside `own/` names a library under test |
| Contract | `make smoke` | Docker, the images (`make images`) | Every adapter image keeps the container contract, one adapter at a time |
| Matrix | `make matrix`, then `make matrix-check` | Docker, the images | Every client against every server, and that the outcomes are the recorded ones |
| Secure ADS | `make secure` | Docker, the images | The cases over TLS for the adapters that declare it, and who is refused |
| ADS over MQTT | `make mqtt` | Docker, the images, a broker image (pulled) | The cases through a broker, for the adapters that declare it |

`make selftest` is the four with Docker. `make smoke-<adapter>` is the contract for one adapter, and `make candidate-<adapter> CANDIDATE_VERSION=...` tests one adapter on another upstream version than its pin.

Every run with Docker makes a network and containers named `ads-interop-<process id>-...` and removes them at its end. `make clean-runs` removes what an interrupted run left; it also ends a run that is still going on the same machine.

### What `make check` runs

- `validate`: `scripts/check-versions.sh` (pins, hashes of the upstream artifacts in the lock files, `published`, the hash of Beckhoff's licence text), the notes of `interop_version` in `RELEASE.md`, `scripts/fixture.py check`.
- `unittests`: `python3 -m unittest discover -s scripts`. They need no image and no network, apart from a server on the loopback address.
- `own-test`: the unit tests of each adapter under `own/`, with the race detector (`make -f own/<name>/Makefile test`). They need Go and, the first time, the Go module proxy. `SKIP_OWN=1` leaves them out and prints that it did; CI never sets it.
- `functionality-check`: `scripts/functionality.py check`. The matrix is valid, `docs/FUNCTIONALITY.md` and the pages of `docs/functionality/` are what `make functionality` writes, the generated parts of `README.md` and `docs/COMPATIBILITY.md` (between `<!-- generated: ... -->` and `<!-- /generated -->`) are up to date, every adapter is named where it has to be, and every evidence of a known difference is a URL or an existing heading of a document here.
- `consumer-check`: REQUIREMENTS.md R1.
- `lint`: `shellcheck`.

When a number in a document is wrong after a change, do not edit it: run `make functionality`.

## Switches

| Variable | For | Effect |
|---|---|---|
| `REQUIRE_SCHEMA=1` | all | Without the Python package `jsonschema`, documents are not checked against `schemas/`, and a line says so. With this set, a run without the package fails, `make check` included. CI and the release set it. `pip install --require-hashes -r scripts/requirements.txt` installs what the workflows use |
| `VERSION`, `REGISTRY` | runs with Docker | The images are `${REGISTRY}/ads-interop-<adapter>:${VERSION}`; `dev` and `ghcr.io/otfabric` by default |
| `BASE_REGISTRY` | `make images`, smoke, mqtt | Where the base images and the broker come from; they are pinned by digest |
| `ADAPTER_IMAGE_<adapter>` | runs with Docker | Another image for one adapter; a `-` of the name is a `_` here |
| `ONLY=<regular expression>` | `make matrix` | Runs the cases whose ids start like it, and prints them. The results go to `reports/part`, the floor is 1 pass, and they count as no evidence: `make matrix-check`, `make record` and a release never read them |
| `RECORD=1` | `make mqtt` | Takes over the outcomes into `docs/functionality/mqtt.json` instead of comparing with it. Run `make functionality` after it, and read the diff: it changes what a release expects. `make record` does the same for the matrix, from `reports/matrix/results.json` |
| `GATE=<adapter>`, `GATE_TABLES=<directory>` | matrix, secure, mqtt | A run for one adapter that is no reference: see [Self-stack runs](#self-stack-runs) |
| `RUN_PREFIX` | runs with Docker | The prefix of the names of containers and networks, `ads-interop` by default |
| `SKIP_OWN=1` | `make check` | Leaves out the unit tests under `own/` |

## Outcomes and floors

A result is `pass`, `fail`, `known-difference`, `unsupported`, `not-tested` or `infra-error` ([schemas/interop-result-v1.schema.json](schemas/interop-result-v1.schema.json)). Only `pass` is a pass. `unsupported` is what one side does not declare, `not-tested` what the run cannot tell, and a `known-difference` is a line of a table of `tests/` with its evidence; a line that no longer reproduces fails the run.

A run fails on any `fail` or `infra-error`, on a stale known difference, and when it has fewer passes than its floor, so a run that tested nothing is no success:

| Run | Floor, in passes of the whole run |
|---|---|
| smoke | 15 times the number of adapters |
| matrix | 20 times the number of pairs of client and server; 1 with `ONLY` |
| secure | 20 times the pairs with a shared CA, and 5 times the pairs with a fingerprint |
| mqtt | 60 times the number of clients; with `GATE`, 60 times the pairs |

A release asks more than the floor: see [below](#how-a-release-judges-results).

### What smoke checks for each transport

A server is started, has to become healthy, answers one request, and is stopped with SIGTERM, once for **every transport that the adapter declares**, each as a case of its own with the transport in its id:

| Case | When the capabilities have |
|---|---|
| `smoke.server.tcp.lifecycle` | a server, and no `mqtt`, or `mqtt` with `tcp: true` |
| `smoke.server.tls.lifecycle` | `secureAds.server` with a mode |
| `smoke.server.mqtt.lifecycle` | `server` in `mqtt` |
| `smoke.server.local-tcp.lifecycle`, `smoke.server.local-unix.lifecycle` | `tcp` or `unix` in `localRouter.router` |

The request is a `read-raw` of `Main.lreal1` by the client of the same adapter over that transport, with the certificates of a test for TLS and a broker of the run for MQTT. An adapter without a client for the transport, or without `read-raw`, passes on health, stop and events alone, and the reason of the case says that nobody asked. `smoke.server.tcp.fixtures` and `smoke.server.mqtt.fixtures` start every fixture on the transports that have a device of their own. The selection is `transports()` of `scripts/selftest.py`, with unit tests.

## What is counted

| Measurement | Counting rule |
|---|---|
| Interoperability test results | Every executed adapter pairing |
| Independent protocol engines | Each distinct engine once per role |
| Independent verification | Pairings between genuinely different protocol engines |

The numbers are generated, in [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md#what-is-counted). The engine of an adapter, for each role, is what `versions.yaml` declares; `Matrix.independent()` and `Matrix.engine_pairs()` of `scripts/functionality.py` count by it, with unit tests. A pair with the same engine on both sides is marked (`=` in the tables, `"sameEngine": true` in `docs/functionality/engines.json`, `same engine` in the summary of a release) and never counts as independent verification. Wrappers, language bindings and versions of a library that share an engine are all run, and every one of their results is kept: they are valuable compatibility evidence, because a binding or a version can fail where the engine does not. They count once where independent verification is counted.

## How a release judges results

`scripts/release-results.py`, in three steps of the Release workflow. Nothing is published when one of them fails.

1. `check <commit> <arch> reports`, on each architecture, before its images are pushed. Each of `smoke`, `matrix`, `secure` and `mqtt` has to be there, valid against the schema, of this commit, of `interop_version` and of this architecture, with every adapter of the Makefile, without a `fail`, an `infra-error` or a stale waiver. Smoke needs 15 passes for each adapter. The matrix has to have exactly the recorded outcome of every case and pair (`docs/functionality/results.json`). Secure ADS has to have every declared pair and case, with the outcome that the case has without TLS, unless a line of `tests/secure-differences.tsv` says otherwise. MQTT is compared with `docs/functionality/mqtt.json`. `make check-release` runs this step on the results of the last `make selftest` of a machine.
2. `images <digests> reports`, after the push: every implementation in every result gets the digest of the image that was tested, `<registry>/ads-interop-<adapter>@sha256:...`.
3. `collect <commit> results . --images`, on both architectures together: the same checks again, every implementation has to name its image by digest, and the outcomes of Secure ADS have to be the same on both. It writes the assets of the release: `<suite>-<arch>.json` unchanged, and `results.md`.

A known difference in a result names its evidence as a URL: an upstream issue, or the heading of a document of this repository at the commit of the run.

What a release contains is `ADAPTERS` and `MQTT_ADAPTERS` of the Makefile, which have to be the entries with `published: true` in `versions.yaml`.

## Self-stack runs

`own/go-ads` is OT Fabric's own stack behind the same contract, as the adapter `otfabric` ([own/go-ads/README.md](own/go-ads/README.md)). It is not in `ADAPTERS`, not in a release, not in `manifest.json`, and never one of the independent implementations.

```sh
make -f own/go-ads/Makefile test                          # its unit tests, no Docker; part of make check
make -f own/go-ads/Makefile image references              # the image from the latest release of the library, and the references
make -f own/go-ads/Makefile smoke interop secure mqtt     # GATE=otfabric
```

With `GATE`, matrix, secure and mqtt run only the pairs with that adapter, as the adapters declare them: it as client against every reference server, every reference client against it, and it against itself. No pair of two references runs, nothing is compared with the recorded outcomes, and `GATE_TABLES` adds the known differences of `own/go-ads/` to those of `tests/`. The results go to `reports/gate/<run>/results.json` and say `"gate": "otfabric"`.

What a result is worth is judged for each pair, by the protocol engine on each side, never by the name of an adapter. Each result with the engine of the own stack on a side says which it is:

| Pair | `evidenceClass` | What it is |
|---|---|---|
| The same engine on every side: the own stack with itself, the cases of its image alone, or anything that wraps its engine | `internal` | Internal interoperability evidence: the engine agrees with itself |
| The own engine on one side, another engine on the other | `independent` | Independent verification of the own stack |
| A result without the own engine (the reference that smoke checks as the other side) | none | No result about the own stack |

The engine of an adapter is what `versions.yaml` declares: `engine`, or `engine_client` and `engine_server` where an upstream has two, and its `upstream` without that. pyads, for one, has the engine of AdsLib as client and its own as server. `functionality.engines()` reads it and `interop_result.classify()` derives the class, both with unit tests; `make check` holds the engines against `wire` of the functionality matrix. A wrapper around the own engine, such as its command-line program, is internal with it under whatever name; that program against its library is not run here, and has those tests in its own repository.

The last lines of a run count the two classes apart. Recorded device traffic is a third category, apart from both classes: it says what a device sent, not whether two live implementations agree. No result here has it, a repository that has such recordings reports them apart from its live results, and the functionality matrix has no letter for it yet.

Neither class is recorded in this repository. `scripts/functionality.py record` refuses a result with `gate` or with an own implementation in it, so the tables and counts of `docs/FUNCTIONALITY.md` and `docs/COMPATIBILITY.md` are of the references among each other only. The results are published by the workflow **Own stack (go-ads)**: its summary has the two classes apart, for both architectures, and its artefacts `own-go-ads-documents-<arch>` have the documents. The repository of the library takes its claims from there.

## CI

- **CI** (`ci.yml`): `make check`, then on amd64 and arm64 `make images smoke matrix matrix-check secure mqtt`, then the release judgement of both architectures without `--images`. On every pull request that changes more than documentation, weekly, and by hand. Documents that `make check` reads count as code there (`pr.yml`).
- **Release** (`release.yml`): the same on both architectures, and the three steps above.
- **Upstream** (`upstream.yml`): each adapter at the latest upstream release, by hand or on its schedule; it changes no pin.
- **Own stack (go-ads)** (`own-go-ads.yml`): by hand only.
