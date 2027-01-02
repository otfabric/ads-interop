#!/usr/bin/env bash
# Runs a command and repeats it when it failed for a reason that is not ours:
# a registry or network that is overloaded, rate limiting or timing out.
#
# Usage: retry.sh <command> [args...]
#
# A failure whose output shows none of the transient signatures below is
# returned at once: a broken build must not be built four times. stdout and
# stderr of the command pass through unchanged.
#
# Environment: RETRY_ATTEMPTS (default 5), RETRY_DELAY seconds before the
#              second attempt (default 10; doubles each time, at most 120).

set -uo pipefail

[[ $# -ge 1 ]] || { echo "usage: retry.sh <command> [args...]" >&2; exit 2; }

attempts="${RETRY_ATTEMPTS:-5}"
delay="${RETRY_DELAY:-10}"

# What registries, proxies and resolvers say when the problem is theirs.
transient='toomanyrequests|Too Many Requests|rate limit|Rate exceeded'
transient+='|50[0-9] (Internal Server Error|Bad Gateway|Service Unavailable|Gateway Time-?out)'
transient+='|error code: 5[0-9][0-9]|status code:? 5[0-9][0-9]|unexpected status.* 5[0-9][0-9]'
transient+='|context deadline exceeded|Client\.Timeout exceeded|TLS handshake timeout|i/o timeout'
transient+='|connection reset by peer|connection refused|unexpected EOF|broken pipe'
# A registry that closes the connection: Go's net/http reports `Get "<url>": EOF`.
transient+='|https?://[^"]*": EOF'
# ADD --checksum: raw.githubusercontent.com now and then answers with something else than the
# file. That is never accepted: each attempt has to have the pinned checksum, and content that
# stays wrong fails the build after the last one.
transient+='|digest mismatch sha256:'
# GHCR answers a push whose layer it mounts from another repository of the
# organisation (a shared base image) with BLOB_UNKNOWN while that layer is
# still being committed; the next push finds it.
transient+='|unknown blob|blob unknown|blob upload unknown|blob upload invalid'
transient+='|failed to fetch oauth token|failed to authorize|failed to do request'
transient+='|[Tt]emporary failure in name resolution|no such host|server misbehaving'
transient+='|net/http: request canceled|TLS handshake|could not resolve host|Could not resolve host'
# The same from inside a build: apt, git, Maven and the Go module proxy.
transient+='|Temporary failure resolving|Could not connect to|Connection timed out|Connection reset'
transient+='|Failed to fetch http|Could not transfer artifact|Transfer failed|proxy\.golang\.org.*(timeout|5[0-9][0-9])'
transient+='|The requested URL returned error: (429|5[0-9][0-9])|RPC failed|early EOF'
# Python's urllib, for the lookups of latest-upstream.py.
transient+='|HTTP Error (429|5[0-9][0-9]):|urlopen error .*(timed out|Connection refused)|TimeoutError: '

log=$(mktemp)
trap 'rm -f "${log}"' EXIT

attempt=1
while true; do
    : > "${log}"
    # Keep the two streams apart for the caller and record both. With pipes, as the
    # shell waits for the end of a pipeline: it goes on before the end of a >(tee),
    # also after a wait, and the log would be read before it is whole.
    {
        { "$@" 2>&3 3>&- 4>&- | tee -a "${log}" 3>&- 4>&-; exit "${PIPESTATUS[0]}"; } 3>&1 1>&4 | tee -a "${log}" >&2 4>&-
        code="${PIPESTATUS[0]}"
    } 4>&1
    [[ "${code}" -eq 0 ]] && exit 0

    if ! grep -qE "${transient}" "${log}"; then
        exit "${code}"
    fi
    if (( attempt >= attempts )); then
        echo "[retry] still failing after ${attempts} attempts: $*" >&2
        exit "${code}"
    fi
    echo "[retry] attempt ${attempt} of ${attempts} failed on what looks like a registry or network problem;" \
         "again in ${delay}s: $1 ${2:-} ..." >&2
    sleep "${delay}"
    attempt=$((attempt + 1))
    delay=$(( delay * 2 > 120 ? 120 : delay * 2 ))
done
