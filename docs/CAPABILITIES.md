# Capabilities

`print-capabilities` says what an adapter image can do, so that a test suite skips what an implementation does not have. The document is one JSON line ([schema](../schemas/ads-capabilities.schema.json)) with the upstream name, version, revision and licence, the roles, and the client operations.

An operation is declared when the adapter performs it with a function of its library. Whether it works against a given server is a result, not a capability: see [COMPATIBILITY.md](COMPATIBILITY.md).

| Operation | beckhoff-dotnet | adslib | ads-rs | ads-client |
|---|---|---|---|---|
| server | yes | no | no | no |
| `device-info`, `state` | yes | yes | yes | yes |
| `read`, `write`, `read-raw`, `write-raw` | yes | yes | yes | yes |
| `symbols`, `notify` | yes | yes | yes | yes |
| `read-value` | yes | no | no | yes |
| `sum-read` | yes | no | yes | yes |

- **adslib** has no function for sum commands. It decodes a few primitive types to text only, so `read-value` is not declared.
- **ads-rs** uploads the types of a device but leaves decoding to the caller.
- **ads-client** asks for `0xFFFFFFFF` bytes when it creates a handle or looks up one symbol or type. The .NET server refuses that length, so the adapter asks for a handle's four bytes itself and uploads all symbols and types before `read-value`.
