# Roadmap

Done: the [container contract](CONTAINER_CONTRACT.md), the fixtures `baseline`, `types`, `methods`, `shapes`, `files` and `transactions`, the adapters of the [README](../README.md), the [functionality matrix](FUNCTIONALITY.md), servers with sum commands, identification and routes over UDP, method calls, and a program for transactions ([TRANSACTIONS.md](TRANSACTIONS.md)), a server that keeps files ([FILES.md](FILES.md)), Secure ADS with certificates, ADS over MQTT with two adapters of its own, and OT Fabric's own stack behind the contract, apart from the references ([own/go-ads](../own/go-ads/README.md)).

## Now

This harness is maintained and not extended: the pins are checked every day and moved when a new version appears, defects are repaired, and results stay reproducible. The functionality of [go-ads](https://github.com/otfabric/go-ads/blob/main/docs/ROADMAP.md) and adsctl is frozen since go-ads v0.31.0.

## Backlog

Ideas without a date or an order. Each waits for a release of somebody else, for evidence, or for somebody who needs it. An issue that says what you need it for is how to begin.


- **A per-item error in a sum read with 0xF080.** No released server here gives one ([COMPATIBILITY.md](COMPATIBILITY.md)).
- **Changes to the route table over ADS** (index groups 801 and 802). No server here has them; the list (803) is in beckhoff-dotnet, without a case.
- **More of Secure ADS.** One server, that of beckhoff-dotnet, and only with a CA. No library here has a pre-shared key, and no server takes a fingerprint. No TwinCAT runtime was asked.
- **A second server for the sum commands 0xF084 to 0xF086.** The first has no server at all here, the others only that of ads-rs ([FUNCTIONALITY.md](FUNCTIONALITY.md#tests)).
- **A file server that is not written here.** The one that keeps files is ([FILES.md](FILES.md)).
- **A release of AdsLib with `AdsFile::Rename`**, to pin in place of a commit.
- **The unit of the notification times**, on a TwinCAT runtime ([COMPATIBILITY.md](COMPATIBILITY.md#notification-times)).
- **Another client**: [RuneRoven/go-ads](https://github.com/RuneRoven/go-ads).
- **ads-async without `compat.py`**, when a release has [pcdshub/ads-async#47](https://github.com/pcdshub/ads-async/pull/47).
- **Array writes of ads-client and typed writes of AdsLib**, when a release fixes [jisotalo/ads-client#203](https://github.com/jisotalo/ads-client/issues/203) or [Beckhoff/ADS#316](https://github.com/Beckhoff/ADS/issues/316).
- **ADS over MQTT with TLS and a login** at the broker.

The licences are checked when an adapter is added.

## Looked at and not used

- [jisotalo/ads-server](https://github.com/jisotalo/ads-server) hands every request to the application, so its sum commands would be written here and prove nothing.
- A TwinCAT runtime is not redistributable here and stays an external peer.
