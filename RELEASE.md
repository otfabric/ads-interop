# Release notes

Each release has a section here: a heading with the version, what changed for users, and a closing `---` line. The Release workflow publishes that section as the notes of the GitHub release, and stops when it is missing. The version is `interop_version` in [versions.yaml](versions.yaml).

## v0.14.0

**Date:** 2026-12-29
**Previous release:** v0.13.0

Contract 1.12, as before. The versions of all implementations are those of v0.13.0, on newer base images.

### Added

- **An image of our own stack**, [`ads-interop-otfabric`](own/go-ads/README.md): go-ads behind the same contract. It has a workflow of its own, is not part of this release, and is no independent implementation.
- **Independent verification is counted by protocol engine**, and no longer by the name of an adapter. A pair with one engine on both sides is marked, and does not count.
- **Four outcomes in every report**: passed, documented difference, unsupported or not tested, and failed, with their share of all cases and of those that ran. `results.json` keeps its finer outcomes.
- **`evidenceClass`** in a result with our own stack on a side: `independent` or `internal`. The field is optional.
- **`make smoke` starts, asks and stops each server once for every transport** that its adapter declares, and checks `version` and a fixture that does not exist against the contract. The contract now describes the commands that need no device.

### Changed

- **A published tag is never replaced.** The release stops when a tag is there with other images. Each build of our own image has a tag of its own, `<go-ads version>-r<run>`, and only `latest` moves.
- **Base images**: Debian trixie-slim of now, Rust 1.101.0, Node 26.15.1, .NET 10.0.16 and Maven 3.10.3. The Java and Rust programs of this repository have Gson 2.15.0, SLF4J 2.0.20 and serde_json 1.0.157.
- **The build compares Beckhoff's licence** with the text that was read.
- **The Python packages of the workflows** are installed with hashes only.

### Fixed

- **`subscribe` and `notify` of `beckhoff-dotnet`** could report a sample of a subscription that the package makes for itself. They now report those of their own handle only.
- **A run for one adapter fails when no pair ran**, and a release cannot be made twice.

For consumers: move the digests together. No operation, flag or document of the contract changed. No TwinCAT runtime was tested.

---

## v0.13.0

**Date:** 2026-12-28
**Previous release:** v0.12.0

Contract 1.12.

### Added

- **aioads over TCP**, as the eighth client of `make matrix`, with its own protocol stack. 218 cases pass with four servers, and 122 are known differences. `print-capabilities` has `"tcp": true` for an adapter that has TCP beside MQTT.
- **`switch-route`**: aioads enables and disables a route over MQTT of a device. No server here has that service.

### Found

- aioads sends the name of a symbol in capitals. TwinCAT takes names in any case, and the test server of pyads does not: `pyads-server-case-of-names`.
- The server of ads-async takes writes to a handle only, has no type table, and gives a `WSTRING` the type ID of a byte. aioads goes by the ID.
- The .NET server for MQTT now and then sends the first sample of a subscription twice. This was observed with `notify` (`first-sample-twice`), and is inferred for `subscribe` (`first-sample-twice-inferred`). `make mqtt` counts it apart, and still fails with any answer that is not documented.

No TwinCAT runtime was tested.

---

## v0.12.0

ADS over MQTT, with two new adapters and contract 1.11.

- **`beckhoff-dotnet-mqtt`**: server and client on Beckhoff's .NET packages 7.0.172, the last ones that have ADS over MQTT.
- **`aioads`**: a client on [aioads](https://pypi.org/project/aioads/), a Python library of its own.
- **`--mqtt` and `--mqtt-network`** say where the broker is and the name of the network. These two adapters have ADS over MQTT only, and the other ones refuse the flags.
- **`make mqtt`** runs 272 cases for each client through a pinned Mosquitto, and looks at a missing device, another network, no broker and a broker that restarts. A release needs its results.
- **aioads in the [functionality matrix](docs/FUNCTIONALITY.md)**, from its source and without cases: `reference` in its data marks that. Some faults of its decoder were seen with made-up data: WSTRING, arrays with three dimensions, BIT members and aliases of structures.
- **Results say whether two implementations talked to each other or through a relay**: such a row has `"through": "relay"` in its `roles`, and the summary of a release counts it apart.
- **A difference that is a race** between two messages is run 5 times. Either answer is taken, the results say how often each came, and any other answer fails.
- **The two do not work with each other**: they expect answers on different topics. [COMPATIBILITY.md](docs/COMPATIBILITY.md#ads-over-mqtt) has this and what else was found, among it that the .NET server does not come back after a restart of the broker.

For consumers: nothing changes for the other adapters. The versions of their implementations are those of v0.11.0. No TwinCAT runtime was tested.

---

## v0.11.0

The services of TwinCAT besides the PLC, with two clients for them and contract 1.10.

- **`tool` in `adslib`** runs `adstool`, the command-line program that Beckhoff has with AdsLib, as it is. It exports and imports the registry, and shows licences, the latency of the real-time system, PCI devices, EtherCAT masters with their slaves and the statistics of the distributed clocks. It starts programs and sets the shared cores. The result has its exit code and what it printed.
- **`log-messages` in `ads-async`** subscribes to the logger and gives the messages.
- **`make smoke`** runs both at the server of `beckhoff-dotnet`. No server here has these services, so what they do with a right answer is for a consumer with a server of its own. [COMPATIBILITY.md](docs/COMPATIBILITY.md) has what `adstool` does differently from what one expects.

For consumers: nothing changes for the operations of before. The versions of all implementations are those of v0.10.0. No TwinCAT runtime was tested.

---

## v0.10.0

Unions, bits, VARIANTs, properties, and arrays in method calls, with contract 1.9.

- **Two methods in the fixture `methods`**: `Lists` has arrays in, out and as the return value, and `Exchange` a VAR_IN_OUT. The clients of `beckhoff-dotnet` and `ads-client` call both at the server of `beckhoff-dotnet`.
- **A fixture `shapes`** with a union, bits, VARIANTs and a property of a function block. No server here can declare these, so it is for a consumer's server and the clients of the references.
- **The client of `beckhoff-dotnet` has `read-value` and `write-value`** for a member or an element of a symbol, a union, a bit, a property and a VARIANT.

For consumers: a server that plays the fixture `methods` has to have both methods. The versions of all implementations are those of v0.9.0. No TwinCAT runtime was tested.

---

## v0.9.0

Programs at a local router, with contract 1.8.

- **`--local-router`** makes the client of `beckhoff-dotnet`, `ads-rs` and `ads-client`, and the server of `beckhoff-dotnet`, a program at the AMS router of its computer: they ask it for a port and need no route. `--ads-port` says which one a server wants.
- **The router of `beckhoff-dotnet` takes such programs** on 127.0.0.1:48900, as before, or on a Unix socket with `--local-socket`.
- **`make smoke` runs all of them** at that router: state, write, read and subscription, over TCP and the socket.
- **`--tls-user` and `--tls-password`** for the clients of `adslib` and `beckhoff-dotnet`: the login of Secure ADS that makes a router add a route. No server here accepts one.
- **`localRouter`, and `login` in `secureAds`**, in the capabilities.
- **The client of `beckhoff-dotnet` asks a device how it stores a `STRING`** before it loads symbols. The first ones were read as Windows-1252, also from a device that has UTF-8.

For consumers: nothing changes without the new flags, except the text of a `STRING` from a device that says it has UTF-8. The versions of all implementations are those of v0.8.0. No TwinCAT runtime was tested.

---

## v0.8.0

Secure ADS with certificates, with contract 1.7.

- **`beckhoff-dotnet` has Secure ADS as a server and a client**, with the router of Beckhoff's package TcpRouter: TLS on port 8016, with certificates of a common CA.
- **`adslib` is built with OpenSSL** and is a client for it, with a common CA or the fingerprint of the server.
- **A new command `tls-target` of `adslib`** starts the target that Beckhoff wrote for the unit tests of AdsLib. It has the state of a device only, takes any certificate, and can answer with TLS 1.2, 1.3 or an error. Its sources are unchanged; a small header of ours stands in for their test library.
- **The server of `beckhoff-dotnet` prints each connection with TLS**: whom its router accepted, or why it rejected it.
- **`make secure`** runs the cases of the fixture `baseline` over TLS, with what has to be refused and for which reason, and `scripts/certificates.py` makes the certificates.
- **`secureAds` in the capabilities** lists the modes.

For consumers: nothing changes without the new flags. The image of adslib has OpenSSL now, and its server for tests is no device. AdsLib does not compare the name in the certificate when it trusts a CA, which is a known difference: `docs/COMPATIBILITY.md`. The versions of all implementations are those of v0.7.0. No library here has a pre-shared key. No TwinCAT runtime was tested.

---

## v0.7.0

A server that keeps files, with contract 1.6.

- **`beckhoff-dotnet` has a system service on port 10000**, from Beckhoff's package SystemServer. It answers with a target description and the routes. Files and the state of index group 240 are added by the adapter, in memory: open, read, write, append, close, delete, rename and list. `docs/FILES.md` says what comes from where. A client that agrees with these files agrees with our reading of the sources, and not with TwinCAT.
- **Client operations `file-append`, `file-rename` and `system-state`**, and `file-list` with a server that has a list.
- **A fixture `files`** and 19 cases that write a file, change it and read it back.
- **`adslib` is built from a commit of Beckhoff/ADS**, 125 after v113.0.33, because no release has a function to rename a file. Its sources were read again for the functionality matrix: Secure ADS, the fingerprint of a device and more are new.

For consumers: the new AdsLib checks more of what a server sends. It drops the notifications of the .NET server, whose length is 4 too low, and refuses the symbols of the server of pyads. Both are listed as known differences and were passes in v0.6.0. A server of beckhoff-dotnet now answers on port 10000, where it did not answer before. The versions of the other implementations did not change. No TwinCAT runtime was tested.

---

## v0.6.0

Two more implementations, everything the seven can do, and a matrix that says so. With contract 1.5.

- **New adapters `plc4x`** (Apache PLC4X 1.0.0, client) **and `pyads`** (3.6.0, server and client). The client of pyads uses AdsLib and is not counted as an independent one; its server is.
- **`ads-async` is a client for ADS too.** It works on current versions of Python through one replaced method, which has nothing to do with ADS: see `docs/CAPABILITIES.md`.
- **16 more client operations**: WriteControl, ReadWrite, values by type, reads by name, single symbols, the type table, the symbol version, subscriptions with a mode and times, sum commands for lengths, handles and notifications, and files. The other adapters offer all of them that their library has.
- **A fixture `types`** with every elementary type at its limits, and 291 cases instead of 86.
- **`docs/FUNCTIONALITY.md`**, generated and checked by CI: what each library has, what its adapter offers, and how far independent implementations confirm it: the behaviour, a part of it, with known deviations, or only that a request is answered. None of these are added up.
- **Notification times**: recorded for each client, which do not agree on the unit. TwinCAT was not asked.
- **Every case has an outcome for every pair**, 8148 of them. One that did not run says why: not declared, nothing to read back, or no such fixture. A missing or double outcome fails the check.
- Every release has the results of its tests on both architectures.

For consumers: `serverOperations` of the existing servers has more entries, and a server has `fixtures` in its capabilities. A null in a result means that the library does not give that field. The versions of the five earlier implementations did not change. No TwinCAT runtime was tested.

---

## v0.5.0

Transactions that a program in the server applies, with contract 1.4.

- **A fixture `transactions`**, with the server of beckhoff-dotnet: a program that assigns a set of values as a whole or not at all, with records, generations and cancellation. It is written from version 0 of the contract in ADR 0007 of go-ads, and shares no code with go-ads. `docs/TRANSACTIONS.md` has the contract, the bytes, the order of the answers, and how a test stops the program, restarts it, changes it or loses an answer. Clients can write to these controls only, so the variables with the values and the log show what the program did.
- **16 scenarios** in the matrix, with ads-client and beckhoff-dotnet as clients. The expected bytes and digests come from the encoder of this repository.
- **Contracts and answers that do not fit**, for a client to refuse: five function blocks, a second fixture `transactions-other-layout`, and eight kinds of wrong answers.
- `call` in beckhoff-dotnet converts structures with arrays, strings and structures in them.

The contract is an experiment and not from Beckhoff. No TwinCAT runtime was tested. The other operations and the upstream versions did not change.

---

## v0.4.0

Calls of PLC methods, with contract 1.3.

- **A client operation `call`**, with beckhoff-dotnet and ads-client, and a server for it with beckhoff-dotnet.
- **A second fixture, `methods`**: a function block with methods for mixed sizes, outputs between inputs, strings, a structure, and no parameters. `baseline` did not change.
- **ads-client and the .NET server agree** on the layout of inputs and results: no padding, and the return value before the outputs. Beckhoff does not publish it. `docs/COMPATIBILITY.md` also lists what the .NET server does with wrong input.

The other operations and the upstream versions did not change. No TwinCAT runtime was tested.

---

## v0.3.0

Identification and routes over UDP port 48899, with contract 1.2.

- **Two client operations**: `identify` and `add-route`, with adslib, ads-rs and ads-async. ads-async has a client role for them now.
- **The server of ads-rs answers both.** It adds a route for the user `Administrator` with the password `1` and answers another one with 0x704. It keeps no route, so an accepted one shows that the messages are right, not that a TwinCAT device would install it.
- **A known difference**: ads-async reads other bytes as the refusal of a route than AdsLib and ads-rs do. `docs/COMPATIBILITY.md` has both forms.

The other operations and the upstream versions did not change. No TwinCAT runtime was tested.

---

## v0.2.1

One fix, in the client of ads-client.

- `sum-read` gave a `protocol-error` when an item failed, instead of the `adsError` of that item. No server here gives an error for a single item of a sum read, so the matrix did not see it; the server of go-ads did.

Nothing else changed: the contract is still 1.1, and the upstream versions are those of v0.2.0.

---

## v0.2.0

Two more servers, for the sum commands that the .NET server does not have.

- **ads-async** is a new adapter: the server of ads-async 0.3.1 (Python, SLAC). It has sum read (0xF080), and reads and writes by name.
- **ads-rs** now has a server too: the device the tests of ads 0.4.4 run against. It has sum write (0xF081), sum read-write (0xF082) and sum read with lengths (0xF083), with an error for each item. It is no complete device; `docs/CAPABILITIES.md` says what it lacks.
- **Container contract 1.1**: the client operations `sum-write` and `sum-read-write`, in beckhoff-dotnet, ads-rs and ads-client, and `serverOperations` in the capabilities of a server. Nothing of 1.0 changed.
- An item of a `sum-read` that failed now has empty `data` in beckhoff-dotnet, as in the other adapters.

No server here gives an error for a single item of a sum read with 0xF080. `docs/COMPATIBILITY.md` lists what independent implementations confirm for each sum command.

---

## v0.1.0

The first release: four independent ADS implementations behind container contract 1.0.

- **beckhoff-dotnet**: Beckhoff.TwinCAT.Ads 8.0.123, server and client
- **adslib**: Beckhoff/ADS v113.0.33, client
- **ads-rs**: ads 0.4.4, client
- **ads-client**: ads-client 2.2.0, client

The clients read the device information and state, read and write by symbol and by address, list the symbols and get notifications. The baseline fixture has the primitive types, strings, an array, a structure, an enumeration and an alias.

The images are for linux/amd64 and linux/arm64. Sum commands cannot be checked yet, because the server does not have them; this and two other known differences are in `docs/COMPATIBILITY.md`.

---
