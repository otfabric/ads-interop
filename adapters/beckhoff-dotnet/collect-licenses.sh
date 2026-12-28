#!/bin/sh
# SPDX-License-Identifier: MIT
# Copies the licence and notice files of every NuGet package that was restored
# to $1, and writes the list of packages. A package without a licence file
# must declare the MIT licence; its copyright line then goes with the text.
#
# The packages of Beckhoff declare a licence file and no SPDX expression, so
# "MIT" in versions.yaml and THIRD_PARTY_NOTICES.md is what somebody read in
# that file. The build holds every such file against the text that was read:
# another text, or none, ends it, and the notices are read again before the
# hash moves (versions.yaml has it as license_sha256).
set -eu
BECKHOFF_LICENSE_SHA256=2c054dee8bb260c9dd57d4728041f96f182eb474f254a6f16c75e6aa02b05d6e
out=$1
mkdir -p "$out"
list=$out/BUNDLED-PACKAGES.txt
echo "NuGet packages in /opt/ads-interop, at the versions of packages.lock.json:" > "$list"
for dir in "$HOME"/.nuget/packages/*/*/; do
    version=$(basename "$dir"); name=$(basename "$(dirname "$dir")")
    spec=$(ls "$dir"*.nuspec)
    mkdir -p "$out/$name"
    find "$dir" -maxdepth 1 -type f \( -iname 'licen[cs]e*' -o -iname 'third*' \) -exec cp {} "$out/$name/" \;
    if [ -z "$(find "$out/$name" -maxdepth 1 -iname 'licen[cs]e*')" ]; then
        grep -q '<license type="expression">MIT</license>' "$spec" || { echo "$name: no licence" >&2; exit 1; }
        { echo "MIT License"; echo; sed -n 's:.*<copyright>\(.*\)</copyright>.*:\1:p' "$spec"; echo
          sed -n '/^Permission is hereby granted/,$p' /usr/share/dotnet/LICENSE.txt; } > "$out/$name/LICENSE"
        grep -q 'Permission is hereby granted' "$out/$name/LICENSE" || { echo "$name: no licence text" >&2; exit 1; }
    fi
    case $name in beckhoff.*)
        found=0
        for file in "$out/$name"/[Ll][Ii][Cc][Ee][Nn][CcSs][Ee]*; do
            [ -f "$file" ] || continue
            found=1
            got=$(sha256sum "$file" | cut -d' ' -f1)
            [ "$got" = "$BECKHOFF_LICENSE_SHA256" ] || { echo "$name $version: $(basename "$file") has the SHA-256 $got, not $BECKHOFF_LICENSE_SHA256: read the licence again" >&2; exit 1; }
        done
        [ "$found" = 1 ] || { echo "$name $version: no licence file to compare" >&2; exit 1; }
    esac
    echo "$name $version" >> "$list"
done
