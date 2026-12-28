# SPDX-License-Identifier: MIT
#
# ads-interop adapter for aioads (Python): a client for ADS over TCP and MQTT.
#
# Build from the repository root: make image-aioads
#
# Upstream: the aioads package on PyPI (MIT), with gmqtt (MIT) as its MQTT
# client. Nothing is vendored or patched; requirements.txt has the hashes.

ARG BASE_REGISTRY=docker.io/library
# python:3.14.11-slim-trixie, multi-arch index (linux/amd64 and linux/arm64).
ARG PYTHON_DIGEST=sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

FROM ${BASE_REGISTRY}/python:3.14.11-slim-trixie@${PYTHON_DIGEST} AS runtime
ARG UPSTREAM_VERSION=0.1.0
ARG ADAPTER_VERSION=dev
COPY adapters/aioads/requirements.txt /tmp/requirements.txt
# At the pin the hashes decide. A candidate build takes what PyPI has.
RUN set -eu; \
    if grep -q "^aioads==${UPSTREAM_VERSION} " /tmp/requirements.txt; then \
        set -- --require-hashes -r /tmp/requirements.txt; \
    else \
        set -- "aioads[gmqtt]==${UPSTREAM_VERSION}"; \
    fi; \
    pip --isolated install --index-url https://pypi.org/simple --only-binary :all: --no-cache-dir --root-user-action ignore \
        --disable-pip-version-check --target /opt/ads-interop/lib "$@"; \
    rm /tmp/requirements.txt; \
    mkdir -p /licenses/python /run/ads-interop; \
    cd /opt/ads-interop/lib; \
    for d in *.dist-info; do \
        n="${d%%-*}"; mkdir -p "/licenses/$n"; \
        find "$d" -type f \( -iname 'LICEN[CS]E*' -o -iname 'COPYING*' -o -iname 'NOTICE*' \) -exec cp {} "/licenses/$n/" \; ; \
        [ -n "$(ls "/licenses/$n")" ] || { echo "no licence for $n"; exit 1; }; \
    done; \
    cp /usr/local/lib/python3.14/LICENSE.txt /licenses/python/; \
    useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin interop; \
    printf '%s\n' '#!/bin/sh' 'exec python3 /opt/ads-interop/main.py "$@"' > /usr/local/bin/ads-interop; \
    chmod +x /usr/local/bin/ads-interop
COPY adapters/aioads/src/main.py /opt/ads-interop/main.py
COPY LICENSE /licenses/ads-interop/LICENSE
COPY fixtures /fixtures
ENV ADAPTER_VERSION=${ADAPTER_VERSION} PYTHONPATH=/opt/ads-interop/lib PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
LABEL org.opencontainers.image.title="ads-interop-aioads" \
      org.opencontainers.image.description="ADS reference client built on aioads, over TCP and MQTT" \
      org.opencontainers.image.source="https://github.com/otfabric/ads-interop" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${ADAPTER_VERSION}"
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/ads-interop"]
CMD ["print-capabilities"]
