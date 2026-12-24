# Release notes

Each release has a section here: a heading with the version, what changed for users, and a closing `---` line. The Release workflow publishes that section as the notes of the GitHub release, and stops when it is missing. The version is `interop_version` in [versions.yaml](versions.yaml).

## v0.1.0

The first release: four independent ADS implementations behind container contract 1.0.

- **beckhoff-dotnet**: Beckhoff.TwinCAT.Ads 8.0.123, server and client
- **adslib**: Beckhoff/ADS v113.0.33, client
- **ads-rs**: ads 0.4.4, client
- **ads-client**: ads-client 2.2.0, client

The clients read the device information and state, read and write by symbol and by address, list the symbols and get notifications. The baseline fixture has the primitive types, strings, an array, a structure, an enumeration and an alias.

The images are for linux/amd64 and linux/arm64. Sum commands cannot be checked yet, because the server does not have them; this and two other known differences are in `docs/COMPATIBILITY.md`.

---
