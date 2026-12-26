# Container contract

Version: **1.4** (`contract_version` in [versions.yaml](../versions.yaml)). A breaking change bumps the major version, an addition the minor one. 1.1 added `sum-write`, `sum-read-write` and `serverOperations`; 1.2 added `identify` and `add-route`; 1.3 added `call` and the fixture `methods`; 1.4 added the fixtures `transactions` and `transactions-other-layout`.

Every adapter image has the same commands, documents and exit codes, so a consumer depends on this document and not on an adapter. `make smoke` checks it for every adapter.

## Commands

```text
ads-interop server [--fixture NAME] [--port N] [--route NETID=IP]...
ads-interop client <operation> --host HOST [flags]
ads-interop print-capabilities
ads-interop print-fixture [NAME]
ads-interop version
```

The image name is `ghcr.io/otfabric/ads-interop-<adapter>`. Images run as user 10001, work with a read-only root file system (a server needs a writable `/run/ads-interop`), and carry the licences of what they contain in `/licenses`.

## Server

It serves the ADS device a [fixture](FIXTURES.md) describes on TCP port 48898, or `--port`, until SIGTERM or SIGINT.

- `serverOperations` in its [capabilities](CAPABILITIES.md) lists the client operations it has an answer for. What it does with another request is not part of the contract.

- A server that declares `identify` or `add-route` answers them on UDP port 48899. It adds a route for the user `Administrator` with the password `1` and answers another user with the ADS error 1796 (0x704). The routes only change the answer: they let no client in. It does not answer a datagram whose tags do not fit it or are not as many as it says.
- `--route NETID=IP` lets a client in: its AMS NetID and its IPv4 address. A router drops the requests of a client it has no route for, so the client sees a timeout or a closed connection. A server without an AMS router checks the flag and answers every client.
- A server is ready when `/run/ads-interop/ready` exists; the health check of the image tests for it.
- stdout has one JSON line when it is ready, `{"event":"ready",...}`, and one when it was told to stop, `{"event":"stopped"}`.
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
| `call` | `--symbol`, `--method`, `--arguments` | `returnValue`, `outputs`: calls a method of a function block. `--arguments` is a JSON object with a value for each input. `returnValue` is null for a method without one, and `outputs` an object |
| `identify` | | `netId`, `name`, `version`: who the device says it is, on UDP. `name` and `version` are null when the library does not give them, which [CAPABILITIES.md](CAPABILITIES.md) then says |
| `add-route` | `--route-name`, `--route-address`, `--username`, `--password` | `{}`: asks the device on UDP to add a route to `--local-netid` at `--route-address` |

The two operations on UDP always use port 48899, whatever `--port` says, and the library's own limit where it takes none: 5 s in adslib, 3 s in ads-rs, 2 s for `add-route` in ads-async. The password goes over the network in clear: use the one above and no real one.

Data is hexadecimal without a prefix, numbers are decimal. `read` and `read-raw` return what the device sends, which may be less than `--length`. In `value`, and in the arguments and results of `call`, a structure is an object, an array a list, and an enumeration its number.

An adapter offers the operations in its [capabilities](CAPABILITIES.md). It answers another one with the error code `unsupported`, whatever the flags. An item of a sum command that failed has empty `data`.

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
| 1 | `ads-error` | The device answered with the ADS error in `adsError` |
| 2 | | Usage error; nothing was sent, and stdout is empty |
| 3 | `unsupported` | The adapter does not have the operation or the role |
| 4 | `timeout` | No answer, or no notification, in time |
| 5 | `protocol-error` | Any other failure, such as an answer the library cannot read |
| 6 | `connect-failed` | No TCP connection |

An adapter that finds the reason of a failure by connecting once more does so after the failure only.
