# SPDX-License-Identifier: MIT
#
# ads-interop adapter for ADS over MQTT with Beckhoff's TwinCAT.Ads packages
# (C#/.NET), server and client. 7.0.172 is the last version of the package
# AdsOverMqtt, and it needs the other packages at the same version. The source is
# that of adapters/beckhoff-dotnet, with MQTT defined.
#
# Build from the repository root: make image-beckhoff-dotnet-mqtt
#
# Upstream: the Beckhoff.TwinCAT.Ads.* packages on nuget.org (MIT). Nothing is
# vendored or patched; packages.lock.json holds the content hashes.

# The .NET images come from the Microsoft registry: BASE_REGISTRY, which every
# adapter build receives, does not apply.
ARG BASE_REGISTRY=docker.io/library
ARG DOTNET_SDK_DIGEST=sha256:20ea3ff66cb468380b277c332b64cf816a385e44179a11f43fbd9385de4b0f60
ARG DOTNET_RUNTIME_DIGEST=sha256:38a23567ebfee147f276c2bca135aaef63899ac076bfd304222803bbcba5f896

FROM --platform=$BUILDPLATFORM mcr.microsoft.com/dotnet/sdk:10.0.405-noble@${DOTNET_SDK_DIGEST} AS build
ARG UPSTREAM_VERSION=7.0.172
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 NUGET_XMLDOC_MODE=skip
WORKDIR /src
COPY adapters/beckhoff-dotnet/nuget.config adapters/beckhoff-dotnet-mqtt/AdsInterop.csproj adapters/beckhoff-dotnet-mqtt/packages.lock.json ./
# At the pin the lock file decides. A candidate build resolves its own.
RUN set -eu; \
    if grep -q ">${UPSTREAM_VERSION}</AdsVersion>" AdsInterop.csproj; then \
        dotnet restore -p:AdsVersion="${UPSTREAM_VERSION}" --locked-mode; \
    else \
        rm packages.lock.json; \
        dotnet restore -p:AdsVersion="${UPSTREAM_VERSION}"; \
    fi
COPY adapters/beckhoff-dotnet/src ./src
RUN dotnet publish -c Release --no-restore -p:AdsVersion="${UPSTREAM_VERSION}" -o /out
# The licence files of every package in the image, and the list of them.
COPY adapters/beckhoff-dotnet/collect-licenses.sh ./
RUN sh collect-licenses.sh /licenses

FROM mcr.microsoft.com/dotnet/runtime:10.0.16-alpine3.24@${DOTNET_RUNTIME_DIGEST} AS runtime
ARG ADAPTER_VERSION=dev
RUN adduser -D -H -u 10001 -s /sbin/nologin interop \
    && mkdir -p /run/ads-interop /licenses/dotnet \
    && chown interop /run/ads-interop \
    && cp /usr/share/dotnet/LICENSE.txt /usr/share/dotnet/ThirdPartyNotices.txt /licenses/dotnet/ \
    && printf '%s\n' '#!/bin/sh' 'exec dotnet /opt/ads-interop/ads-interop.dll "$@"' > /usr/local/bin/ads-interop \
    && chmod +x /usr/local/bin/ads-interop
COPY --from=build /out /opt/ads-interop
COPY --from=build /licenses /licenses
COPY LICENSE /licenses/ads-interop/LICENSE
COPY fixtures /fixtures
ENV ADAPTER_VERSION=${ADAPTER_VERSION} DOTNET_EnableDiagnostics=0 DOTNET_NOLOGO=1 DOTNET_TieredPGO=0
LABEL org.opencontainers.image.title="ads-interop-beckhoff-dotnet-mqtt" \
      org.opencontainers.image.description="ADS over MQTT reference server and client built on Beckhoff's TwinCAT.Ads packages" \
      org.opencontainers.image.source="https://github.com/otfabric/ads-interop" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${ADAPTER_VERSION}"
USER 10001:10001
HEALTHCHECK --interval=2s --timeout=2s --start-period=20s --retries=15 CMD test -f /run/ads-interop/ready
ENTRYPOINT ["/usr/local/bin/ads-interop"]
CMD ["server"]
