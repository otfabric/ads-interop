# SPDX-License-Identifier: MIT
#
# ads-interop adapter for Apache PLC4X (Java): client only.
#
# Build from the repository root: make image-plc4x
#
# Upstream: org.apache.plc4x:plc4j-driver-ads on Maven Central (Apache-2.0).
# Nothing is vendored or patched; checksums.sha256 has the hash of every download.

# The registry of the base images. The digests are of the multi-arch index, so
# a mirror of Docker Hub serves exactly the same images.
ARG BASE_REGISTRY=docker.io/library
# maven:3.9.16-eclipse-temurin-21-alpine, multi-arch index (linux/amd64 and linux/arm64).
ARG MAVEN_DIGEST=sha256:308cba8b638ed7e4658cea3f8399066219466211c805f6d5728c3c9c7614661b
# eclipse-temurin:21.0.13.1_2-jre-alpine-3.24, multi-arch index (linux/amd64 and linux/arm64).
ARG JRE_DIGEST=sha256:5d7689f47d670aca766b9503a70bccc2d73b4eb9221ae8f714ae958313c4ce70

# Jars and classes are the same for every architecture.
FROM --platform=$BUILDPLATFORM ${BASE_REGISTRY}/maven:3.9.16-eclipse-temurin-21-alpine@${MAVEN_DIGEST} AS build
ARG UPSTREAM_VERSION=1.0.0
WORKDIR /src
COPY adapters/plc4x/pom.xml adapters/plc4x/checksums.sha256 adapters/plc4x/fetch.sh ./
# At the pin the checksums decide. A candidate build takes what there is.
RUN set -eu; \
    if grep -q ">${UPSTREAM_VERSION}</plc4x.version>" pom.xml; then mode=check; else mode=record; fi; \
    sh fetch.sh "${mode}" "${UPSTREAM_VERSION}" /out/lib
COPY adapters/plc4x/collect-licenses.sh ./
RUN sh collect-licenses.sh /out/lib /licenses
COPY adapters/plc4x/src ./src
RUN javac -Xlint:all,-processing,-classfile,-serial,-try -Werror --release 21 -encoding UTF-8 -cp '/out/lib/*' -d /out/classes src/interop/*.java

FROM ${BASE_REGISTRY}/eclipse-temurin:21.0.13.1_2-jre-alpine-3.24@${JRE_DIGEST} AS runtime
ARG ADAPTER_VERSION=dev
ARG UPSTREAM_VERSION=1.0.0
# The commit of the release, for the capabilities.
ARG UPSTREAM_SHA=ea229918f5d07700e04d7d69ab1645da679cb700
# The options make a short run start sooner and write no file.
RUN adduser -D -H -u 10001 -s /sbin/nologin interop \
    && mkdir -p /licenses/temurin \
    && cp -RL /opt/java/openjdk/NOTICE /opt/java/openjdk/legal /licenses/temurin/ \
    && printf '%s\n' '#!/bin/sh' 'exec java -XX:-UsePerfData -XX:+UseSerialGC -XX:TieredStopAtLevel=1 -Dorg.slf4j.simpleLogger.defaultLogLevel=warn -cp "/opt/ads-interop/classes:/opt/ads-interop/lib/*" interop.Main "$@"' > /usr/local/bin/ads-interop \
    && chmod 0755 /usr/local/bin/ads-interop
COPY --from=build /out /opt/ads-interop
COPY --from=build /licenses /licenses
COPY LICENSE /licenses/ads-interop/LICENSE
COPY fixtures /fixtures
ENV ADAPTER_VERSION=${ADAPTER_VERSION} UPSTREAM_VERSION=${UPSTREAM_VERSION} UPSTREAM_REVISION=${UPSTREAM_SHA}
LABEL org.opencontainers.image.title="ads-interop-plc4x" \
      org.opencontainers.image.description="ADS reference client built on Apache PLC4X" \
      org.opencontainers.image.source="https://github.com/otfabric/ads-interop" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${ADAPTER_VERSION}"
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/ads-interop"]
CMD ["print-capabilities"]
