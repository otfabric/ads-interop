# Roadmap

Done: container contract 1.5, the fixtures `baseline`, `types`, `methods` and `transactions`, seven adapters, the [functionality matrix](FUNCTIONALITY.md), servers with sum commands, identification and routes over UDP, method calls, and a program for transactions ([TRANSACTIONS.md](TRANSACTIONS.md)).

## Next

- **A per-item error in a sum read with 0xF080.** No released server here gives one ([COMPATIBILITY.md](COMPATIBILITY.md)).
- **The route table over ADS** (index groups 801 to 803). No server here has it.
- **A second server for the sum commands 0xF084 to 0xF086, for files and for a list of a directory.** The first has no server at all here, the others only that of ads-rs ([FUNCTIONALITY.md](FUNCTIONALITY.md#tests)).
- **The unit of the notification times**, on a TwinCAT runtime ([COMPATIBILITY.md](COMPATIBILITY.md#notification-times)).
- **Another client**: [RuneRoven/go-ads](https://github.com/RuneRoven/go-ads).
- **ads-async without `compat.py`**, when a release has [pcdshub/ads-async#47](https://github.com/pcdshub/ads-async/pull/47).
- **Array writes of ads-client and typed writes of AdsLib**, when a release fixes [jisotalo/ads-client#203](https://github.com/jisotalo/ads-client/issues/203) or [Beckhoff/ADS#316](https://github.com/Beckhoff/ADS/issues/316).
- **ADS over MQTT**, through a broker.

The licences are checked when an adapter is added.

## Looked at and not used

- [jisotalo/ads-server](https://github.com/jisotalo/ads-server) hands every request to the application, so its sum commands would be written here and prove nothing.
- A TwinCAT runtime is not redistributable here and stays an external peer.
