# ads-interop

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Independent implementations of ADS, the protocol of Beckhoff TwinCAT devices, in containers behind one command-line contract, for interoperability tests.

**Status: at the start.** There are no adapters and no published images yet. [docs/ROADMAP.md](docs/ROADMAP.md) lists the implementations that come first.

It serves [go-ads](https://github.com/otfabric/go-ads) and [adsctl](https://github.com/otfabric/adsctl), but depends on neither, and any other ADS implementation can use it ([REQUIREMENTS.md](REQUIREMENTS.md)).

## Check the repository

```bash
make check
```

## Documentation

[REQUIREMENTS.md](REQUIREMENTS.md) · [docs/CONTAINER_CONTRACT.md](docs/CONTAINER_CONTRACT.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) · [RELEASE.md](RELEASE.md)

## License

[MIT](LICENSE); bundled implementations keep their own licences. This project is not affiliated with or endorsed by Beckhoff. Beckhoff and TwinCAT are trademarks of Beckhoff Automation.
