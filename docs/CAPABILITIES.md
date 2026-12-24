# Capabilities

`print-capabilities` says what an adapter image can do, so that a test suite skips what an implementation does not have. The document is one JSON line ([schema](../schemas/ads-capabilities.schema.json)) with the upstream name, version, revision and licence, the roles, the operations of the client, and those the server has an answer for.

An operation is declared when the adapter performs it with a function of its library. Whether it works against a given peer is a result, not a capability: see [COMPATIBILITY.md](COMPATIBILITY.md).

## Clients

| Operation | beckhoff-dotnet | adslib | ads-rs | ads-client |
|---|---|---|---|---|
| `device-info`, `state` | yes | yes | yes | yes |
| `read`, `write`, `read-raw`, `write-raw` | yes | yes | yes | yes |
| `symbols`, `notify` | yes | yes | yes | yes |
| `read-value` | yes | no | no | yes |
| `sum-read`, `sum-write`, `sum-read-write` | yes | no | yes | yes |

- **adslib** has no function for sum commands. It decodes a few primitive types to text only, so `read-value` is not declared.
- **ads-rs** uploads the types of a device but leaves decoding to the caller. Its sum read is 0xF083, the others use 0xF080.
- **ads-client** asks for `0xFFFFFFFF` bytes when it creates a handle or looks up one symbol or type. The .NET server refuses that length, so the adapter asks for a handle's four bytes itself and uploads all symbols and types before `read-value`.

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

Only the server of beckhoff-dotnet plays a complete device. The other two are here for the sum commands, which it does not have.

- **beckhoff-dotnet** answers sum commands with ADS error 1793 (0x701, service not supported).
- **ads-async** has one error for a whole sum read: when an item fails, no item is answered. It keeps handles for each connection. Its answer to `device-info` has a second result field, so that no client reads it right.
- **ads-rs** is a client library. Its server is the device its own tests run against, compiled from the unmodified sources of the crate. It gives every item of a sum command an error of its own.
  - It has one name for a handle, `SYMBOL`, with the handle 77. That name is not in the fixture.
  - It serves one connection after the other: a second one waits until the first is closed.
  - It ends with exit code 1 on a sum command whose items do not fit its data.
  - Its device name and version are its own, so `device-info` is not declared.
