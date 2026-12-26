#!/bin/sh
# SPDX-License-Identifier: MIT
#
# Copies the licence and notice files of every jar in $1 to $2, and writes the
# list of jars. A jar without a licence text must declare the Apache License 2.0
# in its pom or in the parent of it; it then gets the text that PLC4X has.
set -eu
jars=$1 out=$2
mkdir -p "$out"
list=$out/BUNDLED-JARS.txt
echo "Jars in /opt/ads-interop/lib, from Maven Central:" > "$list"
apache=$out/plc4j-driver-ads/LICENSE
for jar in "$jars"/plc4j-driver-ads-*.jar "$jars"/*.jar; do
    file=$(basename "$jar" .jar)
    name=${file%-[0-9]*}
    [ ! -d "$out/$name" ] || continue
    mkdir -p "$out/$name" /tmp/jar
    unzip -q -o "$jar" 'LICENSE*' 'NOTICE*' 'META-INF/LICENSE*' 'META-INF/NOTICE*' -d /tmp/jar 2>/dev/null || true
    find /tmp/jar -type f -exec cp {} "$out/$name/" \;
    rm -rf /tmp/jar
    if [ -z "$(find "$out/$name" -name 'LICENSE*')" ]; then
        pom=$(find "$HOME/.m2/repository" -name "$file.pom")
        grep -qs 'Apache-2.0\|Apache License, Version 2.0' "$pom" "$(dirname "$(dirname "$(dirname "$pom")")")"/*parent/*/*.pom \
            || { echo "$name: no licence" >&2; exit 1; }
        cp "$apache" "$out/$name/LICENSE"
    fi
    echo "$file" >> "$list"
done
test -s "$out/plc4j-driver-ads/NOTICE"
