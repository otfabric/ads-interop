#!/bin/sh
# SPDX-License-Identifier: MIT
# Copies the licence and notice files of every NuGet package that was restored
# to $1, and writes the list of packages. A package without a licence file
# must declare the MIT licence; its copyright line then goes with the text.
set -eu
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
    echo "$name $version" >> "$list"
done
