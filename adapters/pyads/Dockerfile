# SPDX-License-Identifier: MIT
#
# ads-interop adapter for pyads (Python): server and client.
#
# Build from the repository root: make image-pyads
#
# Upstream: the pyads package on PyPI (MIT). Its wheel has Beckhoff's AdsLib,
# from the fork stlehmann/ADS, which the client uses. Nothing is vendored or
# patched; requirements.txt has the hashes of the wheels.

ARG BASE_REGISTRY=docker.io/library
# python:3.14.11-slim-trixie, multi-arch index (linux/amd64 and linux/arm64).
ARG PYTHON_DIGEST=sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

FROM ${BASE_REGISTRY}/python:3.14.11-slim-trixie@${PYTHON_DIGEST} AS runtime
ARG UPSTREAM_VERSION=3.6.0
ARG ADAPTER_VERSION=dev
COPY adapters/pyads/requirements.txt /tmp/requirements.txt
# At the pin the hashes decide. A candidate build takes what PyPI has.
RUN set -eu; \
    if grep -q "^pyads==${UPSTREAM_VERSION} " /tmp/requirements.txt; then \
        set -- --require-hashes -r /tmp/requirements.txt; \
    else \
        set -- --no-deps "pyads==${UPSTREAM_VERSION}"; \
    fi; \
    pip --isolated install --index-url https://pypi.org/simple --only-binary :all: --no-cache-dir --root-user-action ignore \
        --disable-pip-version-check --target /opt/ads-interop/lib "$@"; \
    rm /tmp/requirements.txt; \
    mkdir -p /licenses/pyads /licenses/adslib /licenses/python /run/ads-interop; \
    cp "$(find /opt/ads-interop/lib -path '*pyads-*.dist-info*' -name LICENSE)" /licenses/pyads/; \
    sed -n '/^# Copyright (c) 2009/,/^# SOFTWARE/s/^# \{0,1\}//p' /opt/ads-interop/lib/pyads/filetimes.py > /licenses/pyads/LICENSE.filetimes; \
    test -s /licenses/pyads/LICENSE.filetimes; \
    cp /usr/local/lib/python3.14/LICENSE.txt /licenses/python/; \
    useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin interop; \
    chown interop /run/ads-interop; \
    printf '%s\n' '#!/bin/sh' 'exec python3 /opt/ads-interop/main.py "$@"' > /usr/local/bin/ads-interop; \
    chmod +x /usr/local/bin/ads-interop
# The licence of the AdsLib in the wheel, which the wheel leaves out: at the commit that pyads 3.6.0 is built from.
ADD --checksum=sha256:0d2ab8ab94efa42b0b354078179a142edfb229a58024ad472174b501a0a1c9ec --chmod=644 \
    https://raw.githubusercontent.com/stlehmann/ADS/67886519fcec58546be316b3846b1edcb2c829f5/LICENSE /licenses/adslib/LICENSE
COPY adapters/pyads/src/main.py /opt/ads-interop/main.py
COPY LICENSE /licenses/ads-interop/LICENSE
COPY fixtures /fixtures
ENV ADAPTER_VERSION=${ADAPTER_VERSION} PYTHONPATH=/opt/ads-interop/lib PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
LABEL org.opencontainers.image.title="ads-interop-pyads" \
      org.opencontainers.image.description="ADS reference client and test server built on pyads" \
      org.opencontainers.image.source="https://github.com/otfabric/ads-interop" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${ADAPTER_VERSION}"
USER 10001:10001
EXPOSE 48898
HEALTHCHECK --interval=2s --timeout=2s --start-period=20s --retries=15 CMD test -f /run/ads-interop/ready
ENTRYPOINT ["/usr/local/bin/ads-interop"]
CMD ["server"]
