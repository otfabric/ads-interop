# Container contract

Version: **1.12** (`contract_version` in [versions.yaml](../versions.yaml)). A breaking change bumps the major version, an addition the minor one. 1.1 added `sum-write`, `sum-read-write` and `serverOperations`; 1.2 added `identify` and `add-route`; 1.3 added `call` and the fixture `methods`; 1.4 added the fixtures `transactions` and `transactions-other-layout`; 1.5 added the operations from `write-control` to `file-list`, the fixture `types` and `fixtures` in the capabilities; 1.6 added `file-append`, `file-rename`, `system-state` and the fixture `files`; 1.7 added Secure ADS: the `--tls-` flags, `tls-target` and `secureAds` in the capabilities; 1.8 added programs at a local router, and the login of Secure ADS; 1.9 added the fixture `shapes`, two methods to the fixture `methods`, and values of unions, bits and VARIANTs; 1.10 added `tool` and `log-messages`. 1.11 added ADS over MQTT: `--mqtt`, `--mqtt-network` and `mqtt` in the capabilities; 1.12 added `tcp` for an adapter with both, and `switch-route`.

Every adapter image has the same commands, documents and exit codes, so a consumer depends on this document and not on an adapter. `make smoke` checks it for every adapter, and the life of its server once for every transport that the adapter declares ([TESTING.md](../TESTING.md#what-smoke-checks-for-each-transport)).

## Commands

```text
ads-interop server [--fixture NAME] [--port N] [--route NETID=IP]... [--tls-cert FILE --tls-ca FILE] [--local-socket PATH]
ads-interop server --local-router ADDRESS [--fixture NAME] [--ads-port N]
ads-interop server --mqtt HOST:PORT --mqtt-network NAME [--fixture NAME]
ads-interop client <operation> --host HOST [flags]
ads-interop tls-target [--port N] [--tls-version 1.2|1.3] [--error N] [--ams-allowed 0|1]
ads-interop print-capabilities
ads-interop print-fixture [NAME]
ads-interop version
```

The image name is `ghcr.io/otfabric/ads-interop-<adapter>`. The adapters are those of [CAPABILITIES.md](CAPABILITIES.md), which are the references, and `otfabric`: OT Fabric's own stack behind this contract, which declares `upstream.independentEngine: false`, is no reference and is in no release ([own/go-ads/README.md](../own/go-ads/README.md)). Images run as user 10001, work with a read-only root file system (a server needs a writable `/run/ads-interop`), and carry the licences of what they contain in `/licenses`.

## Commands without a device

They need no network and no flags, and `make smoke` runs them with `--network none` and a read-only root file system.

| Command | stdout | Exit code |
|---|---|---|
| `print-capabilities` | One JSON line, the document of [CAPABILITIES.md](CAPABILITIES.md) ([schema](../schemas/ads-capabilities.schema.json)). Its `adapter` is the name of the adapter | 0 |
| `print-fixture [NAME]` | The file `fixtures/NAME/fixture.json` as it is in the image, byte for byte; `baseline` without a name. Every image has every fixture, also those that its server cannot play: `fixtures` in the capabilities says which it can | 0 |
| `print-fixture NAME`, and the image has no such fixture | Nothing. stderr says so, in words for people | 1 |
| `version` | One line of text for people. Its first word is the name of the adapter, and the second the version of the adapter image. What follows is free: the adapters here add the name and the version of the library in brackets, as in `adslib v0.13.0 (AdsLib 113.0.33-125-g86429369)`. A program reads `print-capabilities` instead | 0 |
| Another command | Nothing | 2 |

An image that is started without a command prints its capabilities.

The exit code 1 of `print-fixture` is not the `ads-error` of the [table below](#exit-codes): that table is about a client, and no device is asked here. A caller tells the two apart by the command it ran.

## Server

It serves the ADS device a [fixture](FIXTURES.md) describes on TCP port 48898, or `--port`, until SIGTERM or SIGINT.

- `serverOperations` in its [capabilities](CAPABILITIES.md) lists the client operations it has an answer for, and `fixtures` the fixtures it can play. What it does with another request is not part of the contract.

- A server that declares `identify` or `add-route` answers them on UDP port 48899. It adds a route for the user `Administrator` with the password `1` and answers another user with the ADS error 1796 (0x704). The routes only change the answer: they let no client in. It does not answer a datagram whose tags do not fit it or are not as many as it says.
- `--route NETID=IP` lets a client in: its AMS NetID and its IPv4 address. A router drops the requests of a client it has no route for, so the client sees a timeout or a closed connection. A server without an AMS router checks the flag and answers every client.
- A server is ready when `/run/ads-interop/ready` exists; the health check of the image tests for it.
- stdout has one JSON line when it is ready, `{"event":"ready",...}`, and one when it was told to stop, `{"event":"stopped"}`. With [Secure ADS](#secure-ads) there is one for each connection too.
- An invalid or unknown fixture exits with 2.
- A server that declares `call` has the program of [TRANSACTIONS.md](TRANSACTIONS.md) with the fixture `transactions`. Another server with that fixture has its symbols at most.

Give every client an IP address of its own. An AMS router keeps one connection for each address, so a second one breaks the first.

## Client

A run does one operation and prints one result.

| Flag | Meaning |
|---|---|
| `--host` | The server's name or IPv4 address; required |
| `--port` | TCP port; 48898 by default |
| `--target-netid`, `--target-port` | AMS address of the device; required |
| `--local-netid` | The client's own AMS NetID, the one of the server's route; required |
| `--timeout-ms` | Limit of each wait; 5000 by default |

| Operation | Flags | `result` |
|---|---|---|
| `device-info` | | `name`, `version` with `major`, `minor`, `build` |
| `state` | | `adsState`, `deviceState` |
| `read` | `--symbol`, `--length` | `data`: the value, read by a handle |
| `write` | `--symbol`, `--data` | `{}` |
| `read-raw` | `--index-group`, `--index-offset`, `--length` | `data` |
| `write-raw` | `--index-group`, `--index-offset`, `--data` | `{}` |
| `read-value` | `--symbol` | `value`: decoded by the library, from the type the device declares |
| `symbols` | | `symbols`: `name`, `type`, `size`, `indexGroup`, `indexOffset` of each, in any order |
| `notify` | `--symbol`, `--data` | `samples`: subscribes on change, waits for the first sample, writes `--data`, waits for the next |
| `sum-read` | `--items GROUP:OFFSET:LENGTH,...` | `items`: `adsError` and `data` of each, from one sum command: 0xF080, or 0xF083 with the client of ads-rs |
| `sum-write` | `--items GROUP:OFFSET:DATA,...` | `items`: `adsError` of each, from one sum command (0xF081) |
| `sum-read-write` | `--items GROUP:OFFSET:LENGTH:DATA,...` | `items`: `adsError` and `data` of each, from one sum command (0xF082) |
| `call` | `--symbol`, `--method`, `--arguments` | `returnValue`, `outputs`: calls a method of a function block. `--arguments` is a JSON object with a value for each input. A VAR_IN_OUT is both an input and an output. `returnValue` is null for a method without one, and `outputs` an object |
| `identify` | | `netId`, `name`, `version`: who the device says it is, on UDP. `name` and `version` are null when the library does not give them, which [CAPABILITIES.md](CAPABILITIES.md) then says |
| `add-route` | `--route-name`, `--route-address`, `--username`, `--password` | `{}`: asks the device on UDP to add a route to `--local-netid` at `--route-address` |
| `write-control` | `--ads-state`, `--device-state`, `--data` (optional) | `{}`. An adapter whose library takes no data here refuses `--data` with the code `unsupported` |
| `read-write` | `--index-group`, `--index-offset`, `--length`, `--data` | `data`: one ReadWrite request |
| `write-value` | `--symbol`, `--value` | `{}`: `--value` is JSON, encoded by the library from the type the device declares |
| `read-by-name` | `--symbol`, `--length` | `data`: read with the name in the request (0xF004), without a handle |
| `symbol-info` | `--symbol` | `name`, `type`, `size`, `indexGroup`, `indexOffset`: the entry of one symbol, without the symbol list |
| `types` | | `types`: `name`, `size` and `members` of each, in any order; a member has `name`, `type`, `size` and `offset`. `members` is empty for a type without them |
| `symbol-version` | | `version` (0xF008) |
| `subscribe` | `--symbol`, `--mode`, `--cycle-ms`, `--max-delay-ms`, `--count`, `--writes` (optional) | `samples`: `data` and `timestamp` of each. See below |
| `sum-read-ex`, `sum-read-ex2` | `--items GROUP:OFFSET:LENGTH,...` | As `sum-read`, with 0xF083 and 0xF084: `data` has the length that the device gives |
| `sum-handles` | `--symbols NAME,...` | `items`: `adsError` of each handle, asked for in one sum command. `released`: `adsError` of each handle that was given, released in one |
| `sum-notify` | `--items GROUP:OFFSET:LENGTH,...` | `items`: `adsError` of each subscription, on change, made in one sum command (0xF085). `removed`: `adsError` of each that was made, removed in one (0xF086) |
| `file-read` | `--path` | `data`: the whole file |
| `file-write` | `--path`, `--data` | `{}`: makes or replaces the file |
| `file-delete` | `--path` | `{}` |
| `file-list` | `--path` | `files`: `name` and `size` of each entry of a directory, in any order |
| `file-append` | `--path`, `--data` | `{}`: writes behind what the file has, and makes the file when there is none |
| `file-rename` | `--path`, `--to`, `--overwrite` (0 or 1, optional) | `{}`. A file with the new name is replaced with 1 only |
| `system-state` | | `adsState`, `deviceState`, `restartIndex`, `version`: index group 240 of the system service |
| `tool` | `--data` (optional), and `--` with a command | `exitCode`, `output`, `messages`: runs the command-line program of the library. See below |
| `log-messages` | `--count` | `messages`: `timestamp`, `port`, `sender` and `text` of each. Subscribes to the logger, at AMS port 100 whatever `--target-port` says, and waits for `--count` messages |
| `switch-route` | `--route`, `--switch` | `{}`: disables (1) or enables (2) a route over MQTT for good, or until the restart (3 and 4), with [index group 808](https://infosys.beckhoff.com/content/1033/tc3_grundlagen/18943811979.html) of the system service. `--route` is `MQTT:<address>:<topic>` or `MQTT:<name>` |

`subscribe` asks for `--count` samples in the mode `on-change` or `cyclic`. It waits for the first one, writes each value of `--writes`, waiting for a sample after each, and waits until it has all. Then it unsubscribes. `--cycle-ms` and `--max-delay-ms` are milliseconds, whatever the library calls its unit: the adapter gives the library the value that its documentation asks for, and changes nothing about what the library sends. `timestamp` is the time of the device in ISO 8601 and UTC, as precise as the library gives it.

The file operations, `system-state` and `switch-route` go to the system service, so `--target-port` is 10000 for them. A server that declares `file-write` and plays the fixture `files` keeps what is written, as [FILES.md](FILES.md) has it.

`tool` runs a program that the makers of the library wrote and that is in the image as they have it: `adstool` in adslib. What is behind `--` goes to it as it is, for example `client tool --host ... -- registry export 'HKEY_LOCAL_MACHINE\SOFTWARE'`; the adapter gives it the address, the NetIDs, the port and the certificates. It has the commands for the registry, licences, real-time system, PCI devices, EtherCAT, distributed clocks and starting a program. `--data` is its standard input. `output` is its standard output in hexadecimal, since a file can have any bytes, and `messages` its standard error. The operation succeeds when the program ran to its end: its own success is `exitCode`, and the texts are what this version of the program prints. `--timeout-ms` limits the whole run. After an exit code that is not 0 the adapter connects once, and answers `connect-failed` when that fails.

A field that a library does not give is null. `tests/not-given.tsv` lists these fields for each adapter; null anywhere else fails the tests.

An operation is offered when the library makes the protocol data: a high-level function, or a low-level one together with the request and answer types of the library. An adapter does not make the items of a sum command or take a table apart itself. Where an adapter must, or changes the library, [CAPABILITIES.md](CAPABILITIES.md) says so and the functionality matrix has `adapterCode`.

The two operations on UDP always use port 48899, whatever `--port` says, and the library's own limit where it takes none: 5 s in adslib, 3 s in ads-rs, 2 s for `add-route` in ads-async. The password goes over the network in clear: use the one above and no real one.

Data is hexadecimal without a prefix, numbers are decimal. `read` and `read-raw` return what the device sends, which may be less than `--length`. In `value`, and in the arguments and results of `call`, a structure is an object, an array a list, one list in another for each dimension, and an enumeration its number. A union is an object with every member, and a bit is a boolean. A VARIANT is read as its value alone, null when it is empty, and `write-value` takes `{"type":...,"value":...}` for one, or null. TIME and TIME_OF_DAY are milliseconds, DATE and DATE_AND_TIME seconds since 1970, and the 64-bit forms (LTIME, LTIME_OF_DAY, LDATE, LDATE_AND_TIME) nanoseconds, all as integers. Integers have all their digits, also above 2^53. A REAL is any decimal that rounds to its single.

An adapter offers the operations in its [capabilities](CAPABILITIES.md). It answers another one with the error code `unsupported`, whatever the flags. An item of a sum command that failed has empty `data`.

## Secure ADS

An adapter with `secureAds` in its [capabilities](CAPABILITIES.md) has ADS over TLS on TCP port 8016, or `--port`. The three lists in it name the modes: `client`, `server` and `testTarget`, each with `shared-ca` or `fingerprint`. Another adapter refuses the flags with 2. With them there is no plain ADS, in either direction: nothing falls back to it.

| Flag | Of | Meaning |
|---|---|---|
| `--tls-cert` | client, server | PEM file with the certificate and its private key; required for the others |
| `--tls-ca` | client, server | PEM file with the CA that signed the certificate of the other side |
| `--tls-fingerprint` | client | SHA-256 of the certificate of the server, 64 hexadecimal digits, in place of `--tls-ca` |
| `--tls-user`, `--tls-password` | client | Go together, and with `--tls-fingerprint`: the login that makes a router add a route for the certificate. For an adapter with `login` in `secureAds` |

- The files are mounted by the caller, and readable for user 10001. `scripts/certificates.py` makes a set. No image has a key in it.
- A server with TLS lets in who has a certificate of the CA. It starts without routes, and `--route` changes nothing: that is how the router of beckhoff-dotnet works.
- What the client compares is the choice of its library. The client of beckhoff-dotnet looks for `--host` in the certificate, and that of adslib does not: see [COMPATIBILITY.md](COMPATIBILITY.md#secure-ads).
- A server prints one line for each connection: `{"event":"connection","accepted":...,"netId":...,"certificate":...,"reason":...}`. The reason is that of the library, for one it did not accept.
- `identify` and `add-route` use UDP and have no TLS.

`tls-target` is what a library has for its own unit tests, and **no device**: it answers ReadState with 5 (Run) and 0, for any port, and nothing else. It takes any certificate and any NetID, so it shows how a client behaves and never that somebody was refused for a reason. It makes a certificate for each run. stdout has `{"event":"ready","fingerprint":...,"netId":...}`, then for each connection `{"event":"connection",...}` with what the client sent. `--error` is the error code in its answer to the identification, and `--ams-allowed 0` leaves out the flag that allows ADS.

## Programs at a local router

A program on the computer of an AMS router needs no route: it asks that router for a port. An adapter with `localRouter` in its [capabilities](CAPABILITIES.md) does so (`client`, `server`), or is such a router (`router`), over `tcp` or a `unix` socket. Another adapter refuses the flags with 2.

| Flag | Of | Meaning |
|---|---|---|
| `--local-router` | client | The router: `IP:PORT`, or `unix:` and a path. In place of `--host`, `--port`, `--local-netid` and the `--tls-` flags |
| `--local-router` | server | Serves the device of the fixture as a program at that router. Goes with `--fixture` and `--ads-port` only |
| `--ads-port` | server | The AMS port to ask for; that of the fixture without it |
| `--local-socket` | server | Its own router takes programs at this path, in place of 127.0.0.1:48900 |

- The device then has the NetID of the router, whatever its fixture says. The line `ready` has the address it got.
- To make a container a program of the computer of another one, start it with `--network container:NAME`, and for a socket with the same volume on `/run/ads-interop`.

## ADS over MQTT

An adapter with `mqtt` in its [capabilities](CAPABILITIES.md) has ADS over MQTT in the roles that it names. With `"tcp": true` beside it, it has ADS over TCP too, and `--mqtt` chooses between the two. Otherwise it has nothing else: without the flags it exits with 2. Another adapter refuses them with 2.

| Flag | Of | Meaning |
|---|---|---|
| `--mqtt` | client, server | The broker: `HOST:PORT`. In place of `--host`, `--port`, `--route` and the `--tls-` flags |
| `--mqtt-network` | client, server | The name of the network, which is the first part of each topic. It has no `+` and no `#` |

- The connection to the broker has no TLS and no login. The broker is not part of an image: `make mqtt` runs the one that [versions.yaml](../versions.yaml) pins.
- A server answers every client of its network. There are no routes.
- `connect-failed` means that there is no connection to the broker. A device that is not there is a `timeout`.
- The NetID of each client and server has to be unique in a network: the topics are made of it.

## Output

stdout carries JSON only, except for `print-fixture` and `version`. stderr carries diagnostics for people and is not part of the contract. The result of a client is one line ([schema](../schemas/ads-result.schema.json)):

```json
{"schemaVersion":"1.0","adapter":"adslib","operation":"read","ok":true,"result":{"data":"c7cf"},"error":null}
{"schemaVersion":"1.0","adapter":"adslib","operation":"read","ok":false,"result":null,"error":{"code":"ads-error","adsError":1808,"message":"..."}}
```

`message` is for people and differs between adapters.

## Exit codes

| Code | `error.code` | Meaning |
|---|---|---|
| 0 | | Success |
| 1 | `ads-error` | A client: the device answered with the ADS error in `adsError`. `print-fixture`: the image has no fixture of that name, and stdout is empty |
| 2 | | Usage error; nothing was sent, and stdout is empty |
| 3 | `unsupported` | The adapter does not have the operation or the role |
| 4 | `timeout` | No answer, or no notification, in time |
| 5 | `protocol-error` | Any other failure, such as an answer the library cannot read |
| 6 | `connect-failed` | No TCP connection, to the device or to the broker |

An adapter that finds the reason of a failure by connecting once more does so after the failure only.
