# SPDX-License-Identifier: MIT
#
# ads-interop adapter for ads-client (Node.js): client only.
#
# Build from the repository root: make image-ads-client
#
# Upstream: ads-client on npm (MIT); package-lock.json pins the graph.
# Nothing is vendored or patched.

# The registry of the base images. The digests are of the multi-arch index, so
# a mirror of Docker Hub serves exactly the same images.
ARG BASE_REGISTRY=docker.io/library
# node:26.13.0-trixie-slim, multi-arch index (linux/amd64 and linux/arm64).
ARG NODE_DIGEST=sha256:5adad64f9a1fca2d51972caa65983634c8a774eb300d72b20f7f2a0f60368072

FROM ${BASE_REGISTRY}/node:26.13.0-trixie-slim@${NODE_DIGEST} AS build
ARG UPSTREAM_VERSION=2.2.0
ARG ADAPTER_VERSION=dev
ENV NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_FUND=false NPM_CONFIG_AUDIT=false
WORKDIR /opt/ads-interop
COPY adapters/ads-client/package.json adapters/ads-client/package-lock.json ./
# --ignore-scripts: no install script of any package runs. A candidate build
# resolves its lock file now.
RUN set -eu; \
    if [ "${UPSTREAM_VERSION}" != "$(node -p 'require("./package.json").dependencies["ads-client"]')" ]; then \
        npm pkg set "dependencies.ads-client=${UPSTREAM_VERSION}"; \
        npm install --package-lock-only --ignore-scripts; \
    fi; \
    npm ci --omit=dev --ignore-scripts; \
    integrity="$(node -p 'require("./node_modules/.package-lock.json").packages["node_modules/ads-client"].integrity')"; \
    printf '{"adapterVersion":"%s","upstreamVersion":"%s","upstreamRevision":"%s"}\n' \
        "${ADAPTER_VERSION}" "$(node -p 'require("./node_modules/ads-client/package.json").version')" "${integrity}" > build-info.json
# The licence file of every package, and the list of them.
RUN set -eu; \
    mkdir -p /licenses; \
    echo "npm packages in /opt/ads-interop/node_modules, at the versions of package-lock.json:" > /licenses/BUNDLED-PACKAGES.txt; \
    for dir in node_modules/*/; do \
        name="$(basename "${dir}")"; \
        mkdir -p "/licenses/${name}"; \
        find "${dir}" -maxdepth 1 -type f -iname 'licen[cs]e*' -exec cp {} "/licenses/${name}/" \;; \
        test -n "$(ls "/licenses/${name}")" || { echo "no licence file in ${name}" >&2; exit 1; }; \
        node -p "const p=require('./${dir}package.json'); p.name+' '+p.version+' '+p.license" >> /licenses/BUNDLED-PACKAGES.txt; \
    done
COPY adapters/ads-client/src ./src

FROM ${BASE_REGISTRY}/node:26.13.0-trixie-slim@${NODE_DIGEST} AS runtime
ARG ADAPTER_VERSION=dev
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin interop \
    && printf '%s\n' '#!/bin/sh' 'exec node /opt/ads-interop/src/main.js "$@"' > /usr/local/bin/ads-interop \
    && chmod 0755 /usr/local/bin/ads-interop
COPY --from=build /opt/ads-interop /opt/ads-interop
COPY --from=build /licenses /licenses
COPY LICENSE /licenses/ads-interop/LICENSE
COPY fixtures /fixtures
ENV NODE_ENV=production
LABEL org.opencontainers.image.title="ads-interop-ads-client" \
      org.opencontainers.image.description="ADS reference client built on ads-client" \
      org.opencontainers.image.source="https://github.com/otfabric/ads-interop" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${ADAPTER_VERSION}"
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/ads-interop"]
CMD ["print-capabilities"]
