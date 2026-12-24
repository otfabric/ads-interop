# Contributing to ads-interop

You need GNU make and [shellcheck](https://www.shellcheck.net/); adapters will need Docker.

1. Read [REQUIREMENTS.md](REQUIREMENTS.md). R1 matters most: nothing here knows a library under test.
2. Create a branch and make the change.
3. Run `make check` and open a pull request against `main`.

An adapter brings, in one change: its directory under `adapters/`, its pins in `versions.yaml`, and its entry in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Contributions are licensed under the [MIT License](LICENSE).
