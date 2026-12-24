# Compatibility

What `make matrix` checks: every client against every server, with the cases of [tests/cases.tsv](../tests/cases.tsv). CI runs it on linux/amd64 and linux/arm64. The expected bytes come from [scripts/fixture.py](../scripts/fixture.py), which shares no code with an adapter.

## Versions

| Adapter | Upstream | Version |
|---|---|---|
| beckhoff-dotnet | Beckhoff.TwinCAT.Ads packages | 8.0.123 |
| adslib | Beckhoff/ADS | v113.0.33 |
| ads-rs | ads crate | 0.4.4 |
| ads-client | ads-client | 2.2.0 |

## Against the server of beckhoff-dotnet

| Client | Works | Known differences |
|---|---|---|
| beckhoff-dotnet | everything else | `sum-read` |
| adslib | everything else it declares | `symbols` |
| ads-rs | everything else it declares | `sum-read`, `notify` |
| ads-client | everything else | `sum-read` |

There is one server, so this says nothing about how the clients behave with a TwinCAT runtime. The client and server of beckhoff-dotnet come from the same packages: that pair is no independent evidence, the other three are.

## Known differences

[tests/known-differences.tsv](../tests/known-differences.tsv) lists them with the exact answer that is expected. They never count as passes, and one that no longer reproduces fails the run.

- **`dotnet-server-no-sum`**: the server answers sum commands with ADS error 1793 (0x701, service not supported). No reference here can check sum commands yet.
- **`adslib-old-upload-info`**: AdsLib asks for the size of the symbol list with index group 0xF00C. The server answers 1793 and has 0xF00F only, which the other clients use.
- **`dotnet-server-notification-length`**: in a notification, the server's stream length is 4 less than the bytes that follow it: 22 for one sample of 2 bytes, where 26 bytes follow. It leaves out the stamp count. ads-rs compares the length with the frame and drops the notification without an error; the other clients do not mind.

Seen as well, with a client that is not an adapter: the server keeps the notifications of a client whose connection closed, and sends them to the next connection from the same AMS address. A consumer should delete its notifications, and ignore handles it does not know.
