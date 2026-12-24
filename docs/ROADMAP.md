# Roadmap

No adapter exists yet. The licences are those the projects state; each is checked again when its adapter is added.

## First release

| Adapter | Upstream | Language | Licence | Roles |
|---|---|---|---|---|
| `beckhoff-dotnet` | Beckhoff `Beckhoff.TwinCAT.Ads.*` packages | C# | MIT | server, client, router |
| `adslib` | [Beckhoff/ADS](https://github.com/Beckhoff/ADS) | C++ | MIT | client |
| `ads-rs` | [birkenfeld/ads-rs](https://github.com/birkenfeld/ads-rs) | Rust | MIT or Apache-2.0 | client |
| `ads-client` | [jisotalo/ads-client](https://github.com/jisotalo/ads-client) | TypeScript | MIT | client |

It brings container contract 1.0, a symbol fixture, and the cross-stack matrix in CI.

## Later

- [ads-async](https://github.com/pcdshub/ads-async), [Apache PLC4X](https://github.com/apache/plc4x), [RuneRoven/go-ads](https://github.com/RuneRoven/go-ads) and [jisotalo/ads-server](https://github.com/jisotalo/ads-server)
- ADS over MQTT through a broker

[pyads](https://github.com/stlehmann/pyads) wraps Beckhoff's AdsLib, so it is not an independent reference (R2).

## Seen in a trial

In a trial run, Beckhoff's .NET sample server answered sum commands with error `0x701` (service not supported), so it cannot check them. A TwinCAT runtime is not redistributable here and stays an external peer.
