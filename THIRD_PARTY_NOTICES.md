# Third-party notices

The images contain the software below, unmodified, under its own licences. The full texts are in `/licenses` of each image, with the exact list of packages. The source of this repository contains none of it.

| Image | Contains | Licence |
|---|---|---|
| `ads-interop-beckhoff-dotnet` | [Beckhoff.TwinCAT.Ads](https://www.nuget.org/packages/Beckhoff.TwinCAT.Ads) and its Abstractions, Server, SymbolicServer, TcpRouter and ConfigurationProviders packages, 8.0.123 | MIT |
| | .NET runtime 10.0.12, Microsoft.Extensions and System packages 10.0.16, System.Reactive 7.0.0 | MIT |
| `ads-interop-adslib` | [Beckhoff/ADS](https://github.com/Beckhoff/ADS) v113.0.33 | MIT |
| | libstdc++ and libgcc, linked statically | GPL-3.0 with the GCC Runtime Library Exception |
| `ads-interop-ads-rs` | [ads](https://crates.io/crates/ads) 0.4.4 | MIT OR Apache-2.0 |
| | The crates of `adapters/ads-rs/Cargo.lock` and the Rust standard library | MIT, Apache-2.0, BSD-2-Clause, Unlicense, Unicode-3.0 (see `/licenses/crates/CRATES.txt`) |
| `ads-interop-ads-async` | [ads-async](https://pypi.org/project/ads-async/) 0.3.1 | BSD-3-Clause, SLAC variant |
| | Python 3.14.11 | PSF-2.0 |
| `ads-interop-ads-client` | [ads-client](https://www.npmjs.com/package/ads-client) 2.2.0 | MIT |
| | debug, iconv-lite, ms, safer-buffer | MIT |
| | long | Apache-2.0 |

The adslib and ads-rs images are based on Debian (`debian:trixie-slim`), the ads-client image on `node:26.13.0-trixie-slim`, the ads-async image on `python:3.14.11-slim-trixie`, and the beckhoff-dotnet image on `dotnet/runtime:10.0.12-alpine3.24`. The packages of those base images keep their licences, in `/usr/share/doc` on Debian.

Beckhoff and TwinCAT are trademarks of Beckhoff Automation. This project is not affiliated with or endorsed by Beckhoff.
