# ads-interop-otfabric

[go-ads](https://github.com/otfabric/go-ads), OT Fabric's own ADS stack, behind the [container contract](../../docs/CONTAINER_CONTRACT.md), so that other stacks can test against it. Anything that uses an `ads-interop-<adapter>` image can use this one in its place. Unlike those, it is not a reference: its tags are go-ads versions, and no harness release contains it.

**For testing only.** It serves ADS without authentication to every client that has a route, answers on UDP with a published password, and its Secure ADS uses the certificates that a test makes. Do not expose it to a network you do not control ([SECURITY.md](../../SECURITY.md)). Old images stay available, so check the [go-ads advisories](https://github.com/otfabric/go-ads/security/advisories) for the version you pull.

**Not an independent implementation, and what its results are worth depends on the pair.** The image declares `upstream.independentEngine: false`, and it is never counted as one of the independent implementations of this repository. A result is judged by the protocol engine on each side of its pair, as [versions.yaml](../../versions.yaml) declares it (`engine`), and never by the name of an adapter:

| Pair | Evidence | In the results |
|---|---|---|
| The engine of go-ads on every side: the image with itself, the cases of the image alone, or anything that wraps go-ads | **Internal.** It shows that the engine agrees with itself. In the terms of the [functionality matrix](../../docs/FUNCTIONALITY.md) that is at most the letter O | `"evidenceClass": "internal"` |
| go-ads on one side, another engine on the other | **Independent verification of go-ads.** The other side was written by somebody else, from the same protocol | `"evidenceClass": "independent"` |
| [adsctl](https://github.com/otfabric/adsctl) with go-ads | **Full stack, end to end, and internal**: adsctl wraps the engine of go-ads. Not run here: the image contains the library and no command-line program. adsctl has those tests in its own repository | not in these results |

**Recorded device traffic is a category of its own**, apart from both classes. It answers another question: what a device sent, not whether two live implementations agree. No result of this image has it. go-ads has such recordings in its own repository and reports them apart from these results.

Every result document of such a run says `"gate": "otfabric"` and, for the image, `"independent": false`; each result with the image on a side has its `evidenceClass`, and the last lines of a run count the two classes apart. Independent verification is evidence about go-ads. It is no second opinion about the reference, and it adds nothing to what the references confirm among each other: `scripts/functionality.py record` refuses these results, and no table, count or letter of [FUNCTIONALITY.md](../../docs/FUNCTIONALITY.md) or [COMPATIBILITY.md](../../docs/COMPATIBILITY.md) has them.

**Where the results are published.** In the summary of each run of the [Own stack (go-ads)](https://github.com/otfabric/ads-interop/actions/workflows/own-go-ads.yml) workflow, with the two classes apart, and whole in its artefacts `own-go-ads-documents-amd64` and `own-go-ads-documents-arm64` (`<run>/results.json`, [interop-result-v1](../../schemas/interop-result-v1.schema.json)). go-ads takes its claims from there. A result you publish yourself, naming the implementation and version, is independent evidence too, and we would like to hear about it.

## Use

```sh
docker network create --subnet 10.90.0.0/24 ads
docker run -d --name go-ads --network ads --ip 10.90.0.10 ghcr.io/otfabric/ads-interop-otfabric:<tag> \
    server --route 10.90.0.20.1.1=10.90.0.20
docker run --rm --network ads --ip 10.90.0.20 ghcr.io/otfabric/ads-interop-adslib:<harness version> \
    client state --host 10.90.0.10 --target-netid 192.0.2.10.1.1 --target-port 25000 --local-netid 10.90.0.20.1.1
```

The server prints `{"event":"ready",...}` and writes `/run/ads-interop/ready`, which is also its health check. `print-capabilities` says what it can do, and with which go-ads.

`<tag>` is a go-ads version such as `v0.27.0`, or `latest`, the newest one published. A rebuild of a version replaces its tag, so pin the digest if you need an exact build. The digest is in the summary of the [workflow run](https://github.com/otfabric/ads-interop/actions/workflows/own-go-ads.yml).

| | |
|---|---|
| Upstream | go-ads and its module `adsmqtt`, the latest releases when the image was built |
| Licence | MIT; the licence of every module is in the image under `/licenses` |
| Adapter name | `otfabric` (the name in documents) |
| Contract | 1.12, both roles |
| Client | every operation except `tool`: the library has no command-line tool, that is [adsctl](https://github.com/otfabric/adsctl) |
| Server | every operation except `tool`, `log-messages` and `switch-route`; the fixtures `baseline`, `files`, `methods`, `shapes`, `transactions` and `types` |
| Transports | TCP; UDP (`identify`, `add-route`); Secure ADS with a shared CA as client and server, with a fingerprint and with a login as client; a local router over TCP and a Unix socket as client, registered server and router; ADS over MQTT as client and server |
| Not there | `tls-target`: the library has no test target (exit 3). Serial lines are not in the contract |
| Platforms | linux/amd64 and linux/arm64 |
| Protocol engine | OT Fabric's own |

What the adapter does that a caller should know:

- **Secure ADS as server.** The contract says that a server with `--tls-cert` and `--tls-ca` lets in whoever has a certificate of that CA. go-ads lets in a peer that it knows by NetID and by the name in its certificate, so the adapter takes both from `--route`: the client needs a route, and a certificate that is valid for its address. The certificates of `scripts/certificates.py` are.
- **`connection` events** have `"certificate": null`: the library tells that a connection was accepted, and not with which certificate ([not-given.tsv](not-given.tsv)). The NetID is the one of the route of that address.
- **A lost answer** of [TRANSACTIONS.md](../../docs/TRANSACTIONS.md): the server of go-ads answers every call, so the adapter holds the answer back for 20 s, longer than a client waits.
- **A call that the fixture does not list** is answered with ADS error 1, as the case `method.refused` has it.

## Why it is apart from the other adapters

`REQUIREMENTS.md` R1: nothing under `adapters/`, `fixtures/`, `schemas/`, `scripts/`, `tests/`, the top-level `Makefile` or `compose.yaml` knows a library under test, and CI enforces that. This directory, `.github/workflows/own-go-ads.yml` and the entry `own_implementations` of `versions.yaml` are the one exception. The scripts know no name: they take the image through `ADAPTER_IMAGE_otfabric`, run the pairs with it through `GATE=otfabric`, and read the tables of this directory through `GATE_TABLES`.

No release loop can form (`otfabric/engineering` ADR-0012). This image is built by hand, from the latest go-ads release, and nothing is committed: this repository has no pin of go-ads to bump. No release or required check of go-ads needs the image, and go-ads commits no pin of it. It is not in `ADAPTERS`, not in a harness release and not in `manifest.json`.

## Publishing

Run the **Own stack (go-ads)** workflow by hand, from `main`. It finds the latest releases of go-ads and of `adsmqtt` and the latest harness release, and prints them. On both architectures it builds the image, which runs the unit tests of the adapter with the race detector, then runs everything below, and publishes `:<go-ads version>` and `:latest`. Run from a branch, it stops before publishing. Nothing runs it automatically, so after a go-ads release the image stays on the old version until someone does.

## Test it here

```sh
make -f own/go-ads/Makefile image       # from the latest go-ads release; UPSTREAM_VERSION=... for another
make -f own/go-ads/Makefile references  # pull the reference images of the latest harness release
make -f own/go-ads/Makefile smoke interop secure mqtt
```

`test` is the unit tests of the adapter, without Docker; `make check` of the repository runs them too. `smoke` is the contract, with beckhoff-dotnet as the server for the services that this image does not serve; the server starts, answers one request and stops once on every transport that the image declares: TCP, Secure ADS, ADS over MQTT, and as a router over TCP and over a Unix socket. `interop` is the matrix of `tests/`: this image as client against every reference server, every reference client against this image as server, and this image against itself. `secure` and `mqtt` are the same for Secure ADS and for ADS over MQTT, for the adapters that declare them. No pair of two references runs. The results go to `reports/gate/<run>/results.json`.

With go-ads v0.27.0 (`adsmqtt` v0.1.0) against the references of v0.13.0, on linux/arm64, 2026-12-28:

| Run | Evidence | Pairs | pass | known difference | unsupported | not tested | fail |
|---|---|---|---|---|---|---|---|
| smoke | independent verification | 2 | 51 | 0 | 0 | 0 | 0 |
| | internal | 1 | 69 | 0 | 0 | 0 | 0 |
| interop | independent verification | 12 | 2040 | 272 | 704 | 728 | 0 |
| | internal | 1 | 308 | 4 | 0 | 0 | 0 |
| secure | independent verification | 4 | 223 | 9 | 32 | 11 | 0 |
| | internal | 1 | 86 | 1 | 0 | 3 | 0 |
| mqtt | independent verification | 3 | 652 | 7 | 83 | 74 | 0 |
| | internal | 1 | 268 | 1 | 0 | 3 | 0 |

Smoke has 71 passes more, of beckhoff-dotnet alone: it is checked as the other side, and those are no result about go-ads. The smoke line is of the contract checks as they are now, with a lifecycle for every transport, against beckhoff-dotnet 8.0.123 built here. Unsupported is what one side does not declare, and not tested what a run cannot tell, as everywhere here: neither is a pass.

## Known differences

[known-differences.tsv](known-differences.tsv), [mqtt-differences.tsv](mqtt-differences.tsv), [secure-differences.tsv](secure-differences.tsv) and [secure-says.tsv](secure-says.tsv) are for the pairs with this image what the tables of `tests/` are for the references. They are read after those, only in a run with `GATE_TABLES`, and a line that no longer reproduces fails the run. A known difference is never a pass. There are three kinds:

1. **What a reference does with any server.** The same id and evidence as in `tests/known-differences.tsv` and [COMPATIBILITY.md](../../docs/COMPATIBILITY.md): `adslib-few-types`, `plc4x-needs-online-change-count`, `pyads-server-symbol-strings`, `ads-client-multi-array-size` and so on. Some are seen here for the first time, because this server gives a client what another server does not: AdsLib writes a SINT and a LINT as text (`adslib-writes-text`, COMPATIBILITY.md "Values that arrive wrong"), plc4x reads an LDATE and an LDT 1000 times too large (`plc4x-long-dates-times-1000`) and an enumeration as an empty object (`plc4x-enum-without-value`). The write of 24 bytes that ads-client sends for an array of 12 (`ads-client-multi-array-size`) overwrites the variable behind it here, as COMPATIBILITY.md says of a server that takes a write over several variables.
2. **What the cases expect of one reference.** `handle-is-not-77`: `sum.read-write` expects the handle 77, which is the one handle of the server of ads-rs. This server gives the next free number.
3. **What go-ads does differently**, ids with `go-ads-`. They are open questions for go-ads, and are listed so that they stay visible:

| id | What happens |
|---|---|
| `go-ads-server-no-elementary-types` | The server has no entries for elementary types, neither in the list of types (0xF00E) nor by name (0xF011). The .NET client then reads an LWORD as bytes and cannot write it; ULINT and the others work |
| `go-ads-server-sum-read-ex-failed-item` | In the answer to 0xF083 a failed item has the length 0 and still as many zeros as were asked for. The .NET client goes on by the lengths, and reads the next item from those zeros |
| `go-ads-server-array-symbol-type-65` | The entry of a symbol that is an array has the data type 65. pyads and ads-async have no type for that number; pyads reads such an array from the server of ads-async (`pyads-flat-arrays`) |
| `go-ads-server-refuses-with-1796` | A write to a symbol that is not writable is answered with 1796 (0x704), and an application cannot choose another error. [TRANSACTIONS.md](../../docs/TRANSACTIONS.md) asks for 1827 (0x723). The scenario `protected` runs with 1796 and checks all the rest |
| `go-ads-server-lists-no-dots` | A list of files has no `.` and `..`, which `store.list` expects |
| `go-ads-list-without-dots`, `go-ads-list-ends-at-not-found` | The client leaves `.` and `..` out of a list, and takes "not found" for the end of one, so a directory that does not exist is an empty list |
| `go-ads-file-lookup-first` | The client looks a file up before it reads, writes or deletes it. The server of ads-rs has no such index group and answers 1794 |

In Secure ADS the client ends the handshake when it has seen a certificate with another fingerprint, before it sends its own, so a test target sees no certificate of it (`client-early` in secure-says.tsv).
