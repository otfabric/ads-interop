# Capabilities

`print-capabilities` says what an adapter image can do, so that a test suite skips what an implementation does not have. The document is one JSON line ([schema](../schemas/ads-capabilities.schema.json)) with the upstream name, version, revision and licence, the roles, the operations of the client, and those the server has an answer for.

An operation is declared when the adapter performs it with a function of its library. Whether it works against a given peer is a result, not a capability: see [COMPATIBILITY.md](COMPATIBILITY.md).

## Clients

| Operation | beckhoff-dotnet | adslib | ads-rs | ads-client | ads-async |
|---|---|---|---|---|---|
| `device-info`, `state` | yes | yes | yes | yes | no |
| `read`, `write`, `read-raw`, `write-raw` | yes | yes | yes | yes | no |
| `symbols`, `notify` | yes | yes | yes | yes | no |
| `read-value` | yes | no | no | yes | no |
| `sum-read`, `sum-write`, `sum-read-write` | yes | no | yes | yes | no |
| `call` | yes | no | no | yes | no |
| `identify`, `add-route` (UDP) | no | yes | yes | no | yes |

- **adslib** has no function for sum commands. It decodes a few primitive types to text only, so `read-value` is not declared.
- **ads-rs** uploads the types of a device but leaves decoding to the caller. Its sum read is 0xF083, the others use 0xF080.
- **ads-client** asks for `0xFFFFFFFF` bytes when it creates a handle or looks up one symbol or type. The .NET server refuses that length, so the adapter asks for a handle's four bytes itself and uploads all symbols and types before `read-value`.
- For `call`, the adapter of **ads-client** also gets the handle of the method itself, for the same reason. The library puts the input together, calls, and takes the result apart.
- For `call`, **beckhoff-dotnet** takes and gives a structure as bytes, which the adapter converts. The order of the values and what is between them come from the package.
- **adslib** gives only the NetID of a device it identifies.
- **ads-async** has a client for ADS too, which is not used here yet. Its `identify` gives no version. It reads one form of a refused route only: see [COMPATIBILITY.md](COMPATIBILITY.md#known-differences).
- **beckhoff-dotnet** and **ads-client** have no adapter code for the operations on UDP.

## Servers

| Operation | beckhoff-dotnet | ads-async | ads-rs |
|---|---|---|---|
| `device-info` | yes | no | no |
| `state`, `read-raw` | yes | yes | yes |
| `read`, `write` (by name) | yes | yes | no |
| `write-raw` | yes | no | yes |
| `symbols`, `read-value`, `notify` | yes | no | no |
| `sum-read` | no | 0xF080 | 0xF083 |
| `sum-write` (0xF081), `sum-read-write` (0xF082) | no | no | yes |
| `call`, with the fixtures `methods` and `transactions` | yes | no | no |
| `identify`, `add-route` (UDP) | no | no | yes |

Only the server of beckhoff-dotnet plays a complete device. The other two are here for the sum commands and UDP, which it does not have.

- **beckhoff-dotnet** answers a call with ADS error 1 whenever the application or the package fails, also after the method ran. The code that the application gives is lost.
- **beckhoff-dotnet** always answers a request. To lose an answer, as [TRANSACTIONS.md](TRANSACTIONS.md) has it, the adapter overrides a method that the package marks obsolete.
- **beckhoff-dotnet** answers sum commands with ADS error 1793 (0x701, service not supported).
- **ads-async** has one error for a whole sum read: when an item fails, no item is answered. It keeps handles for each connection. Its answer to `device-info` has a second result field, so that no client reads it right.
- **ads-rs** is a client library. Its server is the device its own tests run against, compiled from the unmodified sources of the crate. It gives every item of a sum command an error of its own.
  - Its answers on UDP are put together in the adapter from the message type of the crate, as the crate's own test does. That type takes only 0 as the invoke ID, so the adapter puts the ID of the request aside and back into the answer.
  - It has one name for a handle, `SYMBOL`, with the handle 77. That name is not in the fixture.
  - It serves one connection after the other: a second one waits until the first is closed.
  - It ends with exit code 1 on a sum command whose items do not fit its data.
  - Its device name and version are its own, so `device-info` is not declared.
