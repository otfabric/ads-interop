# SPDX-License-Identifier: MIT
#
# ads-interop adapter for Beckhoff's AdsLib (C++): client only.
#
# Build from the repository root: make image-adslib
#
# Upstream: https://github.com/Beckhoff/ADS (MIT), built from a commit after
# its last release, which has no function to rename a file.
# Nothing is vendored or patched.

# The registry of the base images. The digests are of the multi-arch index, so
# a mirror of Docker Hub serves exactly the same images.
ARG BASE_REGISTRY=docker.io/library
# debian:trixie-slim, multi-arch index (linux/amd64 and linux/arm64).
ARG DEBIAN_DIGEST=sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4

FROM ${BASE_REGISTRY}/debian:trixie-slim@${DEBIAN_DIGEST} AS build
# The packages of Debian are not pinned one by one, here and in the runtime stage: Debian removes a version from its
# archive when the next one is there, so a pinned version stops building, and the next one is a security fix of the
# same release. The base image is pinned by digest, and what a release contains is fixed by the digest of its image
# (manifest.json), not by this file. The compiler does not get into the image; libssl3t64 does, and its version is in
# the image: dpkg -s libssl3t64.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates g++ git make cmake libssl-dev \
    && rm -rf /var/lib/apt/lists/*
# The version as git describes it, and its commit.
ARG UPSTREAM_VERSION=v113.0.33-125-g86429369
ARG UPSTREAM_SHA=86429369ae9ab01c51ab12c551fb72a7a7caa398
ARG UPSTREAM_REPO=https://github.com/Beckhoff/ADS.git
ARG ADAPTER_VERSION=dev
WORKDIR /src/ads
# A candidate build sets UPSTREAM_SHA too, or empties it to take the tag.
RUN set -eu; \
    git init -q .; \
    git fetch -q --depth 1 "${UPSTREAM_REPO}" "${UPSTREAM_SHA:-refs/tags/${UPSTREAM_VERSION}}"; \
    git checkout -q --detach FETCH_HEAD; \
    actual=$(git rev-parse HEAD); \
    if [ -n "${UPSTREAM_SHA}" ] && [ "${actual}" != "${UPSTREAM_SHA}" ]; then \
        echo "${UPSTREAM_VERSION} is ${actual}, not the pinned ${UPSTREAM_SHA}" >&2; exit 1; \
    fi; \
    echo "${actual}" > /src/REVISION
RUN cmake -S . -B /src/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DWITH_TLS=ON >/dev/null && cmake --build /src/build --target AdsLib AdsTool -j"$(nproc)"
COPY adapters/adslib/src /src/adapter
# The target of AdsLib's own unit tests, with a header instead of their library.
RUN g++ -std=c++17 -O2 -w -DBHF_ADS_TLS -I /src/adapter -I . -I AdsLib -I AdsLib/standalone -c /src/adapter/target.cpp -o /src/target.o
RUN g++ -std=c++17 -O2 -Wall -Wextra -Werror \
      -DADAPTER_VERSION="\"${ADAPTER_VERSION}\"" -DUPSTREAM_VERSION="\"${UPSTREAM_VERSION#v}\"" -DUPSTREAM_REVISION="\"$(cat /src/REVISION)\"" \
      -isystem AdsLib -isystem AdsLib/standalone /src/adapter/main.cpp /src/target.o $(find /src/build -name 'lib*.a') -lssl -lcrypto \
      -static-libstdc++ -static-libgcc -pthread -o /src/ads-interop

FROM ${BASE_REGISTRY}/debian:trixie-slim@${DEBIAN_DIGEST} AS runtime
ARG ADAPTER_VERSION=dev
# OpenSSL, for Secure ADS. Its licence is in /usr/share/doc/libssl3t64.
RUN apt-get update && apt-get install -y --no-install-recommends libssl3t64 && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin interop \
    && mkdir -p /run/ads-interop && chown interop /run/ads-interop
COPY --from=build /src/ads-interop /usr/local/bin/ads-interop
# The command-line program of AdsLib, for the operation "tool".
COPY --from=build /src/build/AdsTool/adstool /usr/local/bin/adstool
COPY --from=build /src/ads/LICENSE /licenses/adslib/LICENSE
# libstdc++ and libgcc are linked statically, under the GCC runtime exception.
COPY --from=build /usr/share/doc/gcc-14-base/copyright /licenses/gcc/copyright
COPY LICENSE /licenses/ads-interop/LICENSE
COPY fixtures /fixtures
LABEL org.opencontainers.image.title="ads-interop-adslib" \
      org.opencontainers.image.description="ADS reference client built on Beckhoff's AdsLib" \
      org.opencontainers.image.source="https://github.com/otfabric/ads-interop" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${ADAPTER_VERSION}"
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/ads-interop"]
CMD ["print-capabilities"]
