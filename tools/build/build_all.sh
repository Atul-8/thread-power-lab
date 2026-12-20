#!/usr/bin/env bash
# Build the four Thread variants on the Linux build machine (th0/th2/th4/th6, 2026-12-14 收敛).
# Usage: source ~/esp/esp-idf/export.sh && tools/build/build_all.sh [th0 th4 ...]
#   RECONFIG=1 tools/build/build_all.sh   # wipe build/<v> first (needed after sdkconfig.defaults changes)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [ "$#" -eq 0 ]; then
    set -- th0 th2 th4 th6
fi

export IDF_TARGET=esp32c5
cd "$ROOT/embedded/firmware-thread"

for v in "$@"; do
    if [ "${RECONFIG:-0}" = "1" ]; then
        echo "== reconfig ${v} =="
        rm -rf "build/${v}"
    fi
    echo "== build ${v} =="
    idf.py -B "build/${v}" \
           -DSDKCONFIG="build/${v}/sdkconfig" \
           -DSDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.${v}" \
           build
done

echo "all requested variants built"