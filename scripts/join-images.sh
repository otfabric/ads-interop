#!/usr/bin/env bash
# Joins the images of both architectures into one tag, and never replaces a tag.
#
# Usage: join-images.sh <image>:<tag> <image>:<build>-<arch>...
#
# A published tag keeps its images for good, so that a test of today can be
# repeated later. When the tag is there already with exactly these images, a
# run that broke off is being repeated, and there is nothing to do. With other
# images the script fails and changes nothing: take another tag.
# A registry that does not answer is not a tag that is free.
set -euo pipefail

[[ $# -ge 2 ]] || { echo "usage: join-images.sh <image>:<tag> <image>:<build>-<arch>..." >&2; exit 2; }
retry="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/retry.sh"
tag=$1
shift

parts() {  # the digests behind a reference: those of an index, or that of a single image
    local raw
    raw=$("${retry}" docker buildx imagetools inspect --raw "$1") || return 1
    if jq -e 'has("manifests")' >/dev/null <<<"${raw}"; then
        jq -r '.manifests[].digest' <<<"${raw}"
    else
        "${retry}" docker buildx imagetools inspect --format '{{.Manifest.Digest}}' "$1"
    fi
}

want=$(for image in "$@"; do parts "${image}" || exit 1; done | sort)
errors=$(mktemp)
trap 'rm -f "${errors}"' EXIT
if have=$(parts "${tag}" 2>"${errors}"); then
    if [[ "$(sort <<<"${have}")" == "${want}" ]]; then
        echo "ok   ${tag} has these images already"
        exit 0
    fi
    echo "FAIL ${tag} is published with other images, and a published tag is not replaced" >&2
    exit 1
elif ! grep -qiE 'not found|manifest unknown|name unknown' "${errors}"; then
    cat "${errors}" >&2
    echo "FAIL ${tag}: whether it is there is not known" >&2
    exit 1
fi
"${retry}" docker buildx imagetools create --tag "${tag}" "$@"
