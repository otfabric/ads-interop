# Roadmap

Done: container contract 1.4, the fixtures `baseline`, `methods` and `transactions`, the adapters beckhoff-dotnet, adslib, ads-rs, ads-client and ads-async, servers with sum commands, identification and routes over UDP, method calls, and a program for transactions ([TRANSACTIONS.md](TRANSACTIONS.md)).

## Next

- **A per-item error in a sum read with 0xF080.** No released server here gives one ([COMPATIBILITY.md](COMPATIBILITY.md)).
- **The route table over ADS** (index groups 801 to 803). No server here has it.
- **More clients**: the ADS client of [ads-async](https://github.com/pcdshub/ads-async), [Apache PLC4X](https://github.com/apache/plc4x) and [RuneRoven/go-ads](https://github.com/RuneRoven/go-ads).
- **ADS over MQTT**, through a broker.

The licences are checked when an adapter is added.

## Looked at and not used

- [jisotalo/ads-server](https://github.com/jisotalo/ads-server) hands every request to the application, so its sum commands would be written here and prove nothing.
- [pyads](https://github.com/stlehmann/pyads) wraps Beckhoff's AdsLib, so its client is not an independent reference (R2). Its test server is its own code and has sum read and sum write, but release 3.6.0 answers no error for an item.
- A TwinCAT runtime is not redistributable here and stays an external peer.
