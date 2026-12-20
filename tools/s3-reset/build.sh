#!/usr/bin/env bash
set -euo pipefail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DST=$HOME/build/s3-reset
rm -rf "$DST"; mkdir -p "$DST"
cp -r "$SRC/main" "$SRC/CMakeLists.txt" "$SRC/sdkconfig.defaults" "$DST/"
cd "$DST"
source "$HOME/esp/esp-idf/export.sh" >/dev/null
idf.py set-target esp32s3
idf.py build
ls -la build/bootloader/bootloader.bin build/partition_table/partition-table.bin build/s3-reset.bin
cat build/flash_args 2>/dev/null || true
