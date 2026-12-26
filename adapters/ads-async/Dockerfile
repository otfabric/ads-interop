# SPDX-License-Identifier: MIT
#
# ads-interop adapter for ads-async (Python, SLAC): server and client.
#
# Build from the repository root: make image-ads-async
#
# Upstream: the ads-async package on PyPI (BSD-3-Clause, SLAC variant).
# Nothing is vendored or patched; requirements.txt has the hash of the wheel.
# The adapter replaces one method while it runs: see src/compat.py.

ARG BASE_REGISTRY=docker.io/library
# python:3.14.11-slim-trixie, multi-arch index (linux/amd64 and linux/arm64).
ARG PYTHON_DIGEST=sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

FROM ${BASE_REGISTRY}/python:3.14.11-slim-trixie@${PYTHON_DIGEST} AS runtime
ARG UPSTREAM_VERSION=0.3.1
ARG ADAPTER_VERSION=dev
COPY adapters/ads-async/requirements.txt /tmp/requirements.txt
# At the pin the hash decides. A candidate build takes what PyPI has.
RUN set -eu; \
    if grep -q "^ads-async==${UPSTREAM_VERSION} " /tmp/requirements.txt; then \
        set -- --require-hashes -r /tmp/requirements.txt; \
    else \
        set -- --no-deps "ads-async==${UPSTREAM_VERSION}"; \
    fi; \
    pip --isolated install --index-url https://pypi.org/simple --only-binary :all: --no-cache-dir --root-user-action ignore \
        --disable-pip-version-check --target /opt/ads-interop/lib "$@"; \
    rm /tmp/requirements.txt; \
    mkdir -p /licenses/ads-async /licenses/python /run/ads-interop; \
    cp "$(find /opt/ads-interop/lib -path '*ads_async-*.dist-info*' -name LICENSE)" /licenses/ads-async/; \
    cp /usr/local/lib/python3.14/LICENSE.txt /licenses/python/; \
    useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin interop; \
    chown interop /run/ads-interop; \
    printf '%s\n' '#!/bin/sh' 'exec python3 /opt/ads-interop/main.py "$@"' > /usr/local/bin/ads-interop; \
    chmod +x /usr/local/bin/ads-interop
COPY adapters/ads-async/src /opt/ads-interop
COPY LICENSE /licenses/ads-interop/LICENSE
COPY fixtures /fixtures
ENV ADAPTER_VERSION=${ADAPTER_VERSION} PYTHONPATH=/opt/ads-interop/lib PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/ads-interop
RUN python3 -m unittest -q
LABEL org.opencontainers.image.title="ads-interop-ads-async" \
      org.opencontainers.image.description="ADS reference server and client built on ads-async" \
      org.opencontainers.image.source="https://github.com/otfabric/ads-interop" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${ADAPTER_VERSION}"
USER 10001:10001
EXPOSE 48898
HEALTHCHECK --interval=2s --timeout=2s --start-period=20s --retries=15 CMD test -f /run/ads-interop/ready
ENTRYPOINT ["/usr/local/bin/ads-interop"]
CMD ["server"]
