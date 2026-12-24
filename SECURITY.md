# Security policy

## Reporting a vulnerability

Do not open a public issue. Report it in a [private advisory](https://github.com/otfabric/ads-interop/security/advisories/new) or to **security@otfabric.io**, with a description, the steps to reproduce it and the affected version.

## Supported versions

| Version | Supported |
|---|---|
| Latest release (none yet) | Yes |
| `main` before the first release | Fixes land here |

Vulnerabilities in a bundled implementation belong with its own project; tell us too, so that the pin can move.

## These are test fixtures

The images this repository will publish are unauthenticated, unencrypted ADS devices, and clients that write to whatever they are pointed at. Never attach a server to a production network, and never point a client at a real device.
