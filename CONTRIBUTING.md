# Contributing to ads-interop

You need Docker, GNU make, Python 3 with `jsonschema`, and [shellcheck](https://www.shellcheck.net/).

1. Read [REQUIREMENTS.md](REQUIREMENTS.md). R1 matters most: nothing here knows a library under test.
2. Create a branch and make the change.
3. Run `make check images selftest` and open a pull request against `main`.

An adapter brings, in one change: its directory under `adapters/`, its pins in `versions.yaml`, its name in `ADAPTERS` of the Makefile, or in `MQTT_ADAPTERS`, in `scripts/latest-upstream.py` and in `.github/workflows/upstream.yml`, its rows in `docs/CAPABILITIES.md` and `docs/COMPATIBILITY.md`, its file in `docs/functionality/implementations/`, and its entry in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

A known difference is recorded only for an answer that is understood, with evidence in the upstream source.

Contributions are licensed under the [MIT License](LICENSE).
