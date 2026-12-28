# SPDX-License-Identifier: MIT
#
# ads-interop-otfabric: OT Fabric's own ADS stack behind the container contract.
# Not an independent implementation: see README.md.
#
# A module in a directory of a repository, as the one for ADS over MQTT, has the
# licence of that repository when it has no file of its own.
#
# Build from the repository root:
#   make -f own/go-ads/Makefile image
#
# The build takes the go-ads release as UPSTREAM_VERSION (the released git tag,
# which is the Go module version) and its commit as UPSTREAM_SHA, and the release
# of its module for ADS over MQTT as UPSTREAM_MQTT_VERSION. There is no pin in
# this repository: the workflow passes the latest releases. A build never uses
# main. go.mod and go.sum here are only a starting point for local work.

ARG BASE_REGISTRY=docker.io/library
# golang:1.27.5-trixie and debian:trixie-slim, multi-arch indexes
# (linux/amd64 and linux/arm64).
ARG GOLANG_DIGEST=sha256:9e90ede802d84ae4c908cea5ebd9751386bd5c925d94e51c45b38844341e4e50
ARG DEBIAN_DIGEST=sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4

FROM ${BASE_REGISTRY}/golang:1.27.5-trixie@${GOLANG_DIGEST} AS build

ARG UPSTREAM_VERSION
ARG UPSTREAM_SHA
ARG UPSTREAM_MQTT_VERSION
ARG ADAPTER_VERSION=dev
ARG GOPROXY=https://proxy.golang.org

ENV CGO_ENABLED=0 GOPROXY=${GOPROXY} GOSUMDB=sum.golang.org GOTOOLCHAIN=local
WORKDIR /src
COPY own/go-ads/go.mod own/go-ads/go.sum own/go-ads/*.go ./
# The unit tests read the fixtures of the harness.
COPY fixtures /fixtures

RUN set -eu; \
    test -n "${UPSTREAM_VERSION}" || { echo "UPSTREAM_VERSION is required" >&2; exit 1; }; \
    test -n "${UPSTREAM_MQTT_VERSION}" || { echo "UPSTREAM_MQTT_VERSION is required" >&2; exit 1; }; \
    echo "${UPSTREAM_SHA}" | grep -Eq '^[0-9a-f]{40}$'; \
    go get "github.com/otfabric/go-ads@${UPSTREAM_VERSION}" "github.com/otfabric/go-ads/adsmqtt@${UPSTREAM_MQTT_VERSION}"; \
    go mod tidy; \
    built="$(go list -m -f '{{.Version}}' github.com/otfabric/go-ads)"; \
    test "${built}" = "${UPSTREAM_VERSION}" || { echo "go.mod has go-ads ${built}, want ${UPSTREAM_VERSION}" >&2; exit 1; }; \
    built="$(go list -m -f '{{.Version}}' github.com/otfabric/go-ads/adsmqtt)"; \
    test "${built}" = "${UPSTREAM_MQTT_VERSION}" || { echo "go.mod has adsmqtt ${built}, want ${UPSTREAM_MQTT_VERSION}" >&2; exit 1; }; \
    go mod download && go mod verify; \
    origin="$(go mod download -json "github.com/otfabric/go-ads@${UPSTREAM_VERSION}" \
        | sed -nE 's/^[[:space:]]*"Hash": "([0-9a-f]{40})".*/\1/p')"; \
    if [ -n "${origin}" ] && [ "${origin}" != "${UPSTREAM_SHA}" ]; then \
        echo "go-ads ${UPSTREAM_VERSION} is commit ${origin}, not ${UPSTREAM_SHA}" >&2; exit 1; \
    fi

RUN set -eu; \
    test -z "$(gofmt -l .)"; \
    go vet ./...; \
    CGO_ENABLED=1 go test -race ./...; \
    go build -trimpath -ldflags "-s -w \
        -X main.adapterVersion=${ADAPTER_VERSION} \
        -X main.upstreamVersion=${UPSTREAM_VERSION} \
        -X main.upstreamRevision=${UPSTREAM_SHA}" \
        -o /out/ads-interop .; \
    mkdir -p /out/licenses/go; \
    cp "$(go env GOROOT)/LICENSE" /out/licenses/go/LICENSE; \
    go version -m /out/ads-interop | awk '$1 == "dep" { print $2, $3 }' > /out/licenses/BUNDLED-MODULES.txt; \
    test -s /out/licenses/BUNDLED-MODULES.txt; \
    while read -r module modversion; do \
        dir="$(go list -m -f '{{.Dir}}' "${module}")"; \
        mkdir -p "/out/licenses/${module}"; \
        for file in "${dir}"/LICENSE* "${dir}"/LICENCE* "${dir}"/COPYING* "${dir}"/NOTICE*; do \
            if [ -f "${file}" ]; then cp "${file}" "/out/licenses/${module}/"; fi; \
        done; \
        if [ -z "$(ls "/out/licenses/${module}")" ]; then \
            root="$(go list -m -f '{{.Dir}}' "${module%/*}" 2>/dev/null || true)"; \
            if [ -n "${root}" ] && [ -f "${root}/LICENSE" ]; then cp "${root}/LICENSE" "/out/licenses/${module}/"; fi; \
        fi; \
        test -n "$(ls "/out/licenses/${module}")" || { echo "no licence file in ${module} ${modversion}" >&2; exit 1; }; \
    done < /out/licenses/BUNDLED-MODULES.txt

FROM ${BASE_REGISTRY}/debian:trixie-slim@${DEBIAN_DIGEST} AS runtime

ARG ADAPTER_VERSION=dev
ARG UPSTREAM_VERSION

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin interop \
    && mkdir -p /run/ads-interop && chown 10001:10001 /run/ads-interop

COPY --from=build /out/ads-interop /usr/local/bin/ads-interop
COPY --from=build /out/licenses /licenses
COPY LICENSE /licenses/ads-interop/LICENSE
COPY fixtures /fixtures
RUN /usr/local/bin/ads-interop print-capabilities

LABEL org.opencontainers.image.title="ads-interop-otfabric" \
      org.opencontainers.image.description="OT Fabric go-ads behind the ads-interop container contract, for testing. Not an independent implementation." \
      org.opencontainers.image.source="https://github.com/otfabric/ads-interop" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${UPSTREAM_VERSION}"

USER 10001:10001
EXPOSE 48898/tcp 8016/tcp 48899/udp

HEALTHCHECK --interval=2s --timeout=2s --start-period=20s --retries=15 CMD test -f /run/ads-interop/ready
ENTRYPOINT ["/usr/local/bin/ads-interop"]
CMD ["server"]
