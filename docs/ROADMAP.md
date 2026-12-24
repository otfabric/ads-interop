# Roadmap

Done: container contract 1.0, the baseline fixture, and the adapters beckhoff-dotnet, adslib, ads-rs and ads-client.

## Next

- **A second server.** Everything here is checked against one, and it has no sum commands ([COMPATIBILITY.md](COMPATIBILITY.md)). [jisotalo/ads-server](https://github.com/jisotalo/ads-server) is the first candidate.
- **More clients**: [ads-async](https://github.com/pcdshub/ads-async), [Apache PLC4X](https://github.com/apache/plc4x) and [RuneRoven/go-ads](https://github.com/RuneRoven/go-ads).
- **ADS over MQTT**, through a broker.

The licences are checked when an adapter is added.

[pyads](https://github.com/stlehmann/pyads) wraps Beckhoff's AdsLib, so it is not an independent reference (R2). A TwinCAT runtime is not redistributable here and stays an external peer.
