# Third-party notices

The images contain the software below, with unmodified files, under its own licences. The full texts are in `/licenses` of each image, with the exact list of packages. The source of this repository contains none of it.

| Image | Contains | Licence |
|---|---|---|
| `ads-interop-beckhoff-dotnet` | [Beckhoff.TwinCAT.Ads](https://www.nuget.org/packages/Beckhoff.TwinCAT.Ads) and its Abstractions, Server, SymbolicServer, SystemServer, TcpRouter and ConfigurationProviders packages, 8.0.123 | MIT |
| | .NET runtime 10.0.12, Microsoft.Extensions and System packages 10.0.16, System.Reactive 7.0.0 | MIT |
| `ads-interop-beckhoff-dotnet-mqtt` | The same packages of Beckhoff with AdsOverMqtt, 7.0.172 | MIT |
| | [MQTTnet](https://github.com/dotnet/MQTTnet) and its ManagedClient 4.3.7.1207, .NET runtime 10.0.12, Microsoft.Extensions and System packages 10.0.3, System.Reactive 6.1.0 | MIT |
| | .NET runtime 10.0.12, Microsoft.Extensions and System packages, System.Reactive | MIT |
| `ads-interop-aioads` | [aioads](https://pypi.org/project/aioads/) 0.1.0 | MIT |
| | [gmqtt](https://github.com/wialon/gmqtt) 0.10.0 | MIT |
| | Python 3.14.11 | PSF-2.0 |
| `ads-interop-adslib` | [Beckhoff/ADS](https://github.com/Beckhoff/ADS), commit 86429369, 125 commits after v113.0.33 | MIT |
| | OpenSSL 3, the Debian package `libssl3t64`, linked dynamically | Apache-2.0 (see `/usr/share/doc/libssl3t64`) |
| | libstdc++ and libgcc, linked statically | GPL-3.0 with the GCC Runtime Library Exception |
| `ads-interop-ads-rs` | [ads](https://crates.io/crates/ads) 0.4.4 | MIT OR Apache-2.0 |
| | The crates of `adapters/ads-rs/Cargo.lock` and the Rust standard library | MIT, Apache-2.0, BSD-2-Clause, Unlicense, Unicode-3.0 (see `/licenses/crates/CRATES.txt`) |
| `ads-interop-ads-async` | [ads-async](https://pypi.org/project/ads-async/) 0.3.1 | BSD-3-Clause, SLAC variant |
| | Python 3.14.11 | PSF-2.0 |
| `ads-interop-plc4x` | [Apache PLC4X](https://plc4x.apache.org/), plc4j-driver-ads and the plc4j modules it needs, 1.0.0 | Apache-2.0, with its NOTICE |
| | Apache Commons Lang, Gson, OSGi annotations and utilities | Apache-2.0 |
| | SLF4J | MIT |
| | Eclipse Temurin 21.0.13.1 (OpenJDK runtime) | GPL-2.0 with the Classpath Exception (see `/licenses/temurin`) |
| `ads-interop-pyads` | [pyads](https://pypi.org/project/pyads/) 3.6.0 | MIT |
| | `filetimes.py` in pyads, by David Buxton | BSD-2-Clause |
| | Beckhoff's AdsLib in pyads, from [stlehmann/ADS](https://github.com/stlehmann/ADS) at 67886519 | MIT |
| | Python 3.14.11 | PSF-2.0 |
| `ads-interop-ads-client` | [ads-client](https://www.npmjs.com/package/ads-client) 2.2.0 | MIT |
| | debug, iconv-lite, ms, safer-buffer | MIT |
| | long | Apache-2.0 |

The adslib and ads-rs images are based on Debian (`debian:trixie-slim`), the ads-client image on `node:26.13.0-trixie-slim`, the ads-async, pyads and aioads images on `python:3.14.11-slim-trixie`, the plc4x image on `eclipse-temurin:21.0.13.1_2-jre-alpine-3.24`, and the beckhoff-dotnet and beckhoff-dotnet-mqtt images on `dotnet/runtime:10.0.12-alpine3.24`. The packages of those base images keep their licences, in `/usr/share/doc` on Debian.

`ads-interop-otfabric` is OT Fabric's own stack and not an image of a release ([own/go-ads/README.md](own/go-ads/README.md)). It is based on `debian:trixie-slim` and contains [go-ads](https://github.com/otfabric/go-ads) and its module `adsmqtt` (MIT), the [Eclipse Paho MQTT Go client](https://github.com/eclipse-paho/paho.mqtt.golang) (EPL-2.0 OR BSD-3-Clause), [gorilla/websocket](https://github.com/gorilla/websocket) (BSD-2-Clause), `golang.org/x/net` and `golang.org/x/sync` (BSD-3-Clause) and the Go runtime and standard library (BSD-3-Clause), in the versions that `/licenses/BUNDLED-MODULES.txt` of the image lists.

Beckhoff and TwinCAT are trademarks of Beckhoff Automation. This project is not affiliated with or endorsed by Beckhoff.
