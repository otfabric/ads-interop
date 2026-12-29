#!/usr/bin/env bash
# Pushes a local image under a tag that is not published yet, and never replaces one.
#
# Usage: push-image.sh <local image> <image>:<tag>
#
# The tag of a build has the run and its attempt. A repeat of only the failed
# jobs keeps the tag that the first job of the run made, so the tag can be there
# already: with the same image there is nothing to do, and with another one the
# script fails and changes nothing. Repeat all jobs then, which gives another tag.
# A registry that does not answer is not a tag that is free.
set -euo pipefail

[[ $# -eq 2 ]] || { echo "usage: push-image.sh <local image> <image>:<tag>" >&2; exit 2; }
retry="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/retry.sh"

# The id of a local image is the digest of its configuration, or of its manifest with the containerd store.
id=$(docker image inspect --format '{{.Id}}' "$1")
errors=$(mktemp)
trap 'rm -f "${errors}"' EXIT
if raw=$("${retry}" docker buildx imagetools inspect --raw "$2" 2>"${errors}"); then
    config=$(jq -r '.config.digest // empty' <<<"${raw}")
    manifest=$("${retry}" docker buildx imagetools inspect --format '{{.Manifest.Digest}}' "$2")
    if [[ "${id}" == "${config}" || "${id}" == "${manifest}" ]]; then
        echo "ok   $2 is this image already"
        exit 0
    fi
    echo "FAIL $2 is published with another image, and a published tag is not replaced: repeat all jobs of the run" >&2
    exit 1
elif ! grep -qiE 'not found|manifest unknown|name unknown' "${errors}"; then
    cat "${errors}" >&2
    echo "FAIL $2: whether it is there is not known" >&2
    exit 1
fi
docker tag "$1" "$2"
"${retry}" docker push --quiet "$2"
