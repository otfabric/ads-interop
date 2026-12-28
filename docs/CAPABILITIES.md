# Capabilities

`print-capabilities` says what an adapter image can do, so that a test suite skips what an implementation does not have. `secureAds` has the modes of Secure ADS. The document is one JSON line ([schema](../schemas/ads-capabilities.schema.json)) with the upstream name, version, revision and licence, the roles, the operations of the client, those the server has an answer for, and the fixtures it can play.

An operation is declared when the library makes or reads the protocol data. Whether it works against a given peer is a result, not a capability: see [COMPATIBILITY.md](COMPATIBILITY.md). What each library has beyond these operations is in [FUNCTIONALITY.md](FUNCTIONALITY.md).

The adapters in the tables below are the references, and each declares `upstream.independentEngine: true`. One more adapter name exists: `otfabric`, OT Fabric's own stack behind the same contract, built apart from the references in [own/go-ads](../own/go-ads/README.md). It declares `upstream.independentEngine: false`, is in no table of this page and in no release, and its page says what it offers.

## Clients

| Operation | beckhoff-dotnet | adslib | ads-rs | ads-client | ads-async | plc4x | pyads | aioads |
|---|---|---|---|---|---|---|---|---|
| `device-info`, `read`, `write`, `read-raw`, `write-raw`, `read-write` | yes | yes | yes | yes | yes | yes | yes | yes |
| `state`, `write-control` | yes | yes | yes | yes | no | yes | yes | yes |
| `read-by-name` | yes | yes | yes | yes | no | yes | no | no |
| `symbol-info`, `notify`, `subscribe` | yes | yes | yes | yes | yes | yes | yes | yes |
| `symbols`, `symbol-version` | yes | yes | yes | yes | no | yes | yes | yes |
| `types` | yes | no | yes | yes | no | yes | no | yes |
| `read-value`, `write-value` | yes | yes | no | yes | yes | yes | yes | `read-value` |
| `sum-read`, `sum-write` | yes | no | yes | yes | no | yes | yes | `sum-read` |
| `sum-read-write` | yes | no | yes | yes | no | no | no | yes |
| `sum-read-ex` | yes | no | yes | no | no | no | no | no |
| `sum-read-ex2` | yes | no | no | no | no | no | no | no |
| `sum-handles` | yes | no | yes | yes | no | no | no | no |
| `sum-notify` | yes | no | yes | no | no | no | no | no |
| `call` | yes | no | no | yes | no | no | no | no |
| `identify`, `add-route` | no | yes | yes | no | yes | yes | yes | no |
| `file-read` | no | yes | yes | no | yes | no | no | no |
| `file-write`, `file-append`, `file-delete`, `file-list` | no | yes | yes | no | no | no | no | no |
| `file-rename` | no | yes | no | no | no | no | no | no |
| `system-state` | yes | no | no | no | no | no | no | no |
| `tool` | no | yes | no | no | no | no | no | no |
| `log-messages` | no | no | no | no | yes | no | no | no |
| `switch-route` | no | no | no | no | no | no | no | yes |

- **beckhoff-dotnet** subscribes in a sum command to handles only: `sum-notify` with another index group is `unsupported`. It has numbers for the file services and no functions; `system-state` is a function of the package.
- **adslib** has no function for sum commands: a caller would have to pack the items itself, which is not done here. `read-value` and `write-value` take the elementary types. It gives only the NetID of a device it identifies, and no sizes in `file-list`. `tool` is `adstool`, built from the same commit and not changed. It is built from a commit after its last release, which has no function to rename a file.
- **ads-rs** uploads the types of a device but leaves decoding to the caller. Its sum read is 0xF083, for `sum-read` too.
- **ads-client** asks for `0xFFFFFFFF` bytes when it creates a handle or looks up one symbol or type, which the .NET server refuses. The adapter asks for a handle's four bytes itself, also that of a method for `call`. When a device refuses to give one symbol, the adapter uploads all symbols and types with the library before `read-value`, `write-value` and `subscribe`. `symbol-info` and `read-by-name` do no such thing, and show the difference.
- **ads-async** gives no version of a device it identifies, asks for messages of 1024 bytes in `log-messages`, gives no kind of a message, and reads one form of a refused route only. Its client does not work on Python 3.11 and later: see [Changes to a library](#changes-to-a-library).
- **plc4x** has all of it in one driver, which connects by uploading the symbols and types and subscribing to two of them. For `read-raw` and the other operations by number, the adapter uses the driver without that part. `subscribe` does the same when `--symbol` is an address in the form of the driver, such as `16416/3:INT`, which `make wire` uses.
- **pyads** uses Beckhoff's AdsLib, from a fork, for its client. Its results are no independent evidence next to those of adslib. It has no function for the type table.
- For `call`, **beckhoff-dotnet** takes and gives a structure as bytes, which the adapter converts. The order of the values and what is between them come from the package.

## Secure ADS

| | beckhoff-dotnet | adslib |
|---|---|---|
| Client | shared CA | shared CA, fingerprint |
| Server | shared CA | no |
| Test target | no | fingerprint |
| Login with a user and a password | client | client |

The other adapters have none. The router of beckhoff-dotnet has a self-signed mode for the connections that it makes, and the adapter offers what the server can check too. See [COMPATIBILITY.md](COMPATIBILITY.md#secure-ads).

No server here accepts a login: the router of beckhoff-dotnet takes connections with a common CA only. So the harness checks the flags of a login and never that one works. A consumer with a server of its own can.

## Programs at a local router

| | beckhoff-dotnet | ads-rs | ads-client |
|---|---|---|---|
| Client | TCP, Unix socket | TCP | TCP |
| Server | TCP, Unix socket | no | no |
| Router | TCP, Unix socket | no | no |

The other adapters have none. adslib and pyads reach the router of a computer through the library of TwinCAT, which is not in an image.

## ADS over MQTT

Two adapters have ADS over MQTT. beckhoff-dotnet-mqtt has nothing else, so it is not in the other tables. aioads has the same operations over TCP.

| | beckhoff-dotnet-mqtt | aioads |
|---|---|---|
| Upstream | Beckhoff.TwinCAT.Ads packages 7.0.172 | aioads 0.1.0, with gmqtt 0.10.0 |
| Client | yes | yes |
| Server | yes, with the fixtures `baseline` and `types` | no |
| `read-by-name`, `write-value` | yes | no |
| `sum-read`, `sum-read-write` | no | yes |
| `device-info`, `state`, `write-control`, `read`, `write`, `read-raw`, `write-raw`, `read-write`, `read-value`, `symbols`, `symbol-info`, `symbol-version`, `types`, `notify`, `subscribe` | yes | yes |

- **beckhoff-dotnet-mqtt** has the source of beckhoff-dotnet. The package AdsOverMqtt has no release for the version 8 that beckhoff-dotnet uses, so this is the last version 7 of all of them. Its sum commands have other types in that version, and are not offered.
- **beckhoff-dotnet-mqtt** ends with an exception of the package when a client with a subscription is closed. The operation is done by then, so the adapter gives its result and writes the exception to stderr.
- **aioads** reads and writes a symbol by its address and uses no handles. It decodes each notification: the adapter gives it a decoder that leaves the bytes, through its interface `ISymbolParser`. It takes no data in `write-control`.
- **aioads** hides that a device refuses to give its types, and has None for the elements of an array then. `read-value` of the adapter reports the error of the device instead, for a type that is not elementary.

## Servers

| Operation | beckhoff-dotnet | ads-rs | ads-async | pyads |
|---|---|---|---|---|
| `device-info` | yes | no | no | no |
| `state`, `read-raw` | yes | yes | yes | yes |
| `read`, `write`, `symbol-info` | yes | no | yes | yes |
| `write-raw`, `write-control` | yes | yes | no | yes |
| `read-value` | yes | no | yes | no |
| `symbols`, `types`, `symbol-version`, `read-by-name`, `read-write`, `write-value`, `notify`, `subscribe` | yes | no | no | no |
| `sum-read` | no | yes | yes | yes |
| `sum-write` | no | yes | no | yes |
| `sum-read-write`, `sum-read-ex`, `sum-handles`, `sum-notify` | no | yes | no | no |
| `call` | yes | no | no | no |
| `identify`, `add-route` | no | yes | no | no |
| `file-read`, `file-write`, `file-delete` | yes | yes | no | no |
| `file-append`, `file-rename`, `file-list`, `system-state` | yes | no | no | no |
| Fixtures | `baseline`, `files`, `methods`, `transactions`, `transactions-other-layout`, `types` | `baseline` | `baseline`, `types` | `baseline`, `types` |

The sum read is 0xF080, and 0xF083 in ads-rs. Only the server of beckhoff-dotnet plays a complete device. The others are here for what it does not have: sum commands and UDP.

- **beckhoff-dotnet** answers a call with ADS error 1 whenever the application or the package fails, also after the method ran. The code that the application gives is lost. It answers sum commands with ADS error 1793 (0x701, service not supported).
- **beckhoff-dotnet** always answers a request. To lose an answer, as [TRANSACTIONS.md](TRANSACTIONS.md) has it, the adapter overrides a method that the package marks obsolete.
- **beckhoff-dotnet** has the system service of the package on port 10000. The package has no files and no index group 240 there: the adapter answers these, see [FILES.md](FILES.md). Their agreement is with our reading of the sources, and no evidence for what Beckhoff's own service does.
- **beckhoff-dotnet** leaves a WriteControl to the application: the adapter keeps the state and gives it back.
- **ads-async** has one error for a whole sum read: when an item fails, no item is answered. It keeps handles for each connection. Its answer to `device-info` has a second result field, so that no client reads it right. It accepts a notification and never sends a sample.
- **pyads** has a server for tests of its own, written in Python and independent of AdsLib. It does not answer a request for something it does not have, nor any later request on that connection.
- **ads-rs** is a client library. Its server is the device its own tests run against, compiled from the unmodified sources of the crate. It gives every item of a sum command an error of its own.
  - It has one file. A read gives the same bytes whatever was written, so a write is accepted and proves no more than that.
  - Its answers on UDP are put together in the adapter from the message type of the crate, as the crate's own test does. That type takes only 0 as the invoke ID, so the adapter puts the ID of the request aside and back into the answer.
  - It has one name for a handle, `SYMBOL`, with the handle 77. That name is not in the fixture.
  - It serves one connection after the other: a second one waits until the first is closed.
  - It ends with exit code 1 on a sum command whose items do not fit its data.
  - Its device name and version are its own, so `device-info` is not declared.

## Limits of the code that is written here

An adapter adds no protocol logic. Where this repository has code of its own that takes part in a test, a pass says that a library agrees with that code, and the code has limits:

| Code | What it is | Limits |
|---|---|---|
| The file server, [Files.cs](../adapters/beckhoff-dotnet/src/Files.cs) | Index groups 120 to 133 and 240 of the system service of beckhoff-dotnet, written from Beckhoff's AdsLib and documentation ([FILES.md](FILES.md)) | In memory, and gone with the container. 64 MiB for all files together, 64 open files and 64 lists; beyond that the answer is 1802 (0x70A) or 1814 (0x716). Binary mode only. No request makes or removes a directory. It is our reading of the sources, **not what TwinCAT does**: `adapterCode` in the functionality matrix |
| The transactions program, [Transactions.cs](../adapters/beckhoff-dotnet/src/Transactions.cs) | The program of the fixture `transactions`, for a contract that is not from Beckhoff ([TRANSACTIONS.md](TRANSACTIONS.md)) | C#, and no PLC code. 8 records, 2 of them for `Cancel`; one decision in each cycle of 10 ms; one structure of four members. An online change moves a counter and nothing else. It shows nothing about when a method runs on a device |
| The relay for ADS over MQTT, in [selftest.py](../scripts/selftest.py) | A program between aioads and Beckhoff's packages, which do not hear each other ([COMPATIBILITY.md](COMPATIBILITY.md#ads-over-mqtt)) | For `make mqtt` only, and in no image. It repeats the documents of devices, retained, and the messages as they are, between two networks that it is told. No TLS, no login, one broker. What passes through it is **no direct interoperability**, and is recorded with the relay in the name of the pair |
| The relay of `make wire`, in [wire.py](../scripts/wire.py) | Copies the bytes between a client and a server and prints each AMS packet | It reads the AMS header and the times of a subscription, changes nothing, and is for TCP only. The letter W of the functionality matrix means that a request was seen, not that it was right |
| The answers on UDP of ads-rs, in its adapter | Put together from the message type of the crate, as the crate's own test does | One user and one password, see [CONTAINER_CONTRACT.md](CONTAINER_CONTRACT.md#server). The routes change the answer and let nobody in |
| The expected bytes, [fixture.py](../scripts/fixture.py) | Lays out the symbols and types of a fixture, with no code of an adapter | The types that the fixtures use, and the alignment that [FIXTURES.md](FIXTURES.md) describes. A layout that TwinCAT would choose otherwise is not found by it |
| The certificates, [certificates.py](../scripts/certificates.py) | A CA, a second CA and a certificate for each name, made for each run | P-256 only, valid for 30 days, IP addresses as the only names, no revocation. The keys of the CAs are deleted when the certificates are made |

None of it is a product, and none is hardened against a peer that is not one of these tests ([SECURITY.md](../SECURITY.md)).

## Changes to a library

One, and it is outside ADS. `_BlockingRequest.wait` of ads-async 0.3.1 gives coroutines to `asyncio.wait`, which Python 3.11 and later refuse, so that no function of the client that waits for an answer works. [compat.py](../adapters/ads-async/src/compat.py) replaces that method while the adapter runs. It refuses any other version of the package, and has a test that also shows that the original still fails. The change is proposed upstream in [pcdshub/ads-async#47](https://github.com/pcdshub/ads-async/pull/47): this file goes away with a release that has it.
