# Security policy

## Reporting a vulnerability

Do not open a public issue. Report it in a [private advisory](https://github.com/otfabric/ads-interop/security/advisories/new) or to **security@otfabric.io**, with a description, the steps to reproduce it and the affected version.

## Supported versions

| Version | Supported |
|---|---|
| Latest release | Yes |
| Older releases | No |

A fix is a new release with new image digests: an image that was published is not replaced.

Vulnerabilities in a bundled implementation belong with its own project; tell us too, so that the pin can move.

## These are test fixtures

The images are unauthenticated, unencrypted ADS devices, and clients that write to whatever they are pointed at. Never attach a server to a production network, and never point a client at a real device.
