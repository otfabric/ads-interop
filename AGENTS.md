# AGENTS.md — ads-interop

## What this is

Independent ADS implementations in containers behind one contract, used as oracles by go-ads and adsctl. Adapters: beckhoff-dotnet, ads-rs, ads-async and pyads (server and client), adslib, ads-client, plc4x and aioads (clients), and beckhoff-dotnet-mqtt (server and client over MQTT only). `own/go-ads` is OT Fabric's own stack behind the same contract: no reference, in no release, and its results are never recorded. Profile: **interoperability**.

## Organisation standards

This repository follows **otfabric/engineering policy 1.11**, profile **interoperability** (`.otfabric/policy.yaml`, mode `enforce`). Where this file and the organisation standards disagree, this file wins here — say so in your report.

## Where the truth lives

| Question | Source |
|---|---|
| What this repository must and must not do | REQUIREMENTS.md |
| Commands, documents, exit codes | docs/CONTAINER_CONTRACT.md, schemas/ |
| Expected bytes | fixtures/, scripts/fixture.py |
| Cases and known differences | tests/, run by scripts/selftest.py |
| What works between adapters | docs/COMPATIBILITY.md, docs/FUNCTIONALITY.md (generated) |
| What each implementation has | docs/functionality/implementations/ |
| Pins | versions.yaml, checked by `make validate` |
| How it is tested, and how a release judges results | TESTING.md |
| What comes next | docs/ROADMAP.md |

## Hard rules

1. Nothing outside documentation names a library under test (`make consumer-check`).
2. Nothing floats: upstream sources and base images are pinned, and versions.yaml mirrors the pins.
3. Skips and known differences are never counted as passes.
4. Every redistributed component is in THIRD_PARTY_NOTICES.md; images whose licence forbids redistribution are not published.
5. An adapter offers what its library makes or reads, and no protocol logic of its own. An exception is marked `adapterCode` and listed in docs/CAPABILITIES.md.
6. An adapter opens no second connection while its library has one: a router keeps one for each address.
7. The release tag equals `interop_version`.

## Commands

- `make check` after any change.
- `make images selftest` after a change to an adapter, a fixture, a schema or a case; `make image-<adapter>` rebuilds one.
- `make record` after a matrix run whose outcomes should change, and `make wire` after a change to what a client sends. Both write the numbers of README.md and docs/COMPATIBILITY.md between `<!-- generated: ... -->` and `<!-- /generated -->`: never edit those by hand, run `make functionality`. A pass that is lost needs a line in tests/lost-coverage.tsv that says why.
- `make candidate-<adapter> CANDIDATE_VERSION=...` tests another upstream version.

## Git and releases

Work on a branch and open a PR. Do not push to `main`, push tags or publish images unless the maintainer asks in the session.
