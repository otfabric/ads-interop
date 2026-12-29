# SPDX-License-Identifier: MIT
#
# ads-interop adapter for the ads crate, ads-rs (Rust): client and server.
#
# Build from the repository root: make image-ads-rs
#
# Upstream: the ads crate on crates.io (MIT OR Apache-2.0); Cargo.lock pins the graph.
# Nothing is vendored or patched. The server is the device of the crate's own
# tests: src/server.rs compiles it from the sources cargo verified, with the
# same "test" configuration the crate uses for it.

# The registry of the base images. The digests are of the multi-arch index, so
# a mirror of Docker Hub serves exactly the same images.
ARG BASE_REGISTRY=docker.io/library
# rust:1.101.0-slim-trixie, multi-arch index (linux/amd64 and linux/arm64).
ARG RUST_DIGEST=sha256:80ef3a39857119e38e07dec5b547e64e0834a0454a94786fd3b4addf82d18f97
# debian:trixie-slim, multi-arch index (linux/amd64 and linux/arm64).
ARG DEBIAN_DIGEST=sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979

FROM ${BASE_REGISTRY}/rust:1.101.0-slim-trixie@${RUST_DIGEST} AS build
ARG UPSTREAM_VERSION=0.4.4
ARG ADAPTER_VERSION=dev
WORKDIR /src/adapter
COPY adapters/ads-rs/Cargo.toml adapters/ads-rs/Cargo.lock adapters/ads-rs/collect-licenses.sh ./
COPY adapters/ads-rs/src ./src
# At the pin, --locked refuses any drift. A candidate build moves only the ads
# crate in the lock file and is locked again from there on.
RUN set -eu; \
    pinned=$(sed -n 's/^ads = { version = "=\([^"]*\)".*/\1/p' Cargo.toml); \
    if [ "${pinned}" != "${UPSTREAM_VERSION}" ]; then \
        sed -i "s/^ads = { version = \"=${pinned}\"/ads = { version = \"=${UPSTREAM_VERSION}\"/" Cargo.toml; \
        cargo update --package ads --precise "${UPSTREAM_VERSION}"; \
    fi; \
    cargo fetch --locked; \
    checksum=$(awk '$0 == "name = \"ads\"" { found = 1 } found && /^checksum = / { gsub(/checksum = |"/, ""); print; exit }' Cargo.lock); \
    test -n "${checksum}"; \
    cp -R "$(find "${CARGO_HOME}/registry/src" -mindepth 2 -maxdepth 2 -type d -name "ads-${UPSTREAM_VERSION}")" upstream; \
    ADAPTER_VERSION="${ADAPTER_VERSION}" UPSTREAM_VERSION="${UPSTREAM_VERSION}" UPSTREAM_REVISION="sha256:${checksum}" \
        cargo build --locked --offline --release --bin ads-interop; \
    cargo rustc --locked --offline --release --bin ads-interop-server -- --cfg test -A explicit_builtin_cfgs_in_flags
RUN set -eu; \
    sh ./collect-licenses.sh /licenses/crates; \
    doc=$(rustc --print sysroot)/share/doc/rust; \
    mkdir -p /licenses/rust-std; \
    cp -R "${doc}/COPYRIGHT-library.html" "${doc}/licenses" /licenses/rust-std/

FROM ${BASE_REGISTRY}/debian:trixie-slim@${DEBIAN_DIGEST} AS runtime
ARG ADAPTER_VERSION=dev
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin interop \
    && mkdir -p /run/ads-interop \
    && chown interop /run/ads-interop
COPY --from=build /src/adapter/target/release/ads-interop /src/adapter/target/release/ads-interop-server /usr/local/bin/
COPY --from=build /licenses /licenses
COPY LICENSE /licenses/ads-interop/LICENSE
COPY fixtures /fixtures
LABEL org.opencontainers.image.title="ads-interop-ads-rs" \
      org.opencontainers.image.description="ADS reference client and server built on the ads crate (ads-rs)" \
      org.opencontainers.image.source="https://github.com/otfabric/ads-interop" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${ADAPTER_VERSION}"
USER 10001:10001
EXPOSE 48898 48899/udp
HEALTHCHECK --interval=2s --timeout=2s --start-period=20s --retries=15 CMD test -f /run/ads-interop/ready
ENTRYPOINT ["/usr/local/bin/ads-interop"]
CMD ["print-capabilities"]
