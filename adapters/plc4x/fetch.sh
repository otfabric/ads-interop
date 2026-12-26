#!/bin/sh
# SPDX-License-Identifier: MIT
#
# Fetches the jars of pom.xml, in the directory of the adapter.
#
# Usage: fetch.sh check|record <upstream version> <output directory>
#
# check: checksums.sha256 has the SHA-256 of every file that Maven downloads, the
# parts of its plugin included. A file that is not in it, or differs, fails the build.
# record: writes checksums.sha256, for a new pin or a candidate.
#   docker run --rm -v "$PWD/adapters/plc4x:/src" -w /src <the maven image> sh fetch.sh record <version> /tmp/lib
set -eu
case "$1" in
    check) mode="-Daether.artifactResolver.postProcessor.trustedChecksums.failIfMissing=true" ;;
    record) mode="-Daether.artifactResolver.postProcessor.trustedChecksums.record=true"; rm -f checksums.sha256 ;;
    *) echo "usage: fetch.sh check|record <upstream version> <output directory>" >&2; exit 2 ;;
esac
mvn --batch-mode --no-transfer-progress --quiet dependency:copy-dependencies \
    "-Dplc4x.version=$2" "-DoutputDirectory=$3" -DincludeScope=runtime \
    -Daether.trustedChecksumsSource.summaryFile=true \
    "-Daether.trustedChecksumsSource.summaryFile.basedir=$PWD" \
    -Daether.trustedChecksumsSource.summaryFile.originAware=false \
    -Daether.artifactResolver.postProcessor.trustedChecksums=true \
    -Daether.artifactResolver.postProcessor.trustedChecksums.checksumAlgorithms=SHA-256 \
    "$mode"
