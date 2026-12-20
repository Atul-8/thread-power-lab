#!/usr/bin/env bash
# Build the esp-matter sensors example for esp32c5 and export the flashable artifacts.
# Runs inside WSL (Ubuntu-24.04) with IDF 6.1.1 + esp-matter at ~/build/matter/esp-matter.
#
#   bash tools/build/build_matter.sh --dest experiments/matter-s1-no-sleep/build61 [--job s1]
#
# Copy-back layout mirrors flash_args: bootloader/, partition_table/, ota_data_initial.bin,
# sensors.bin, flash_args (offsets 0x2000 / 0xc000 / 0x1d000 / 0x20000).
set -eo pipefail

MATTER_ROOT="${MATTER_ROOT:-$HOME/build/matter}"
SRC_DIR="$MATTER_ROOT/esp-matter/examples/sensors"
DEST=""
JOB=""
CLEAN=0
EXTRA_DEFAULTS=""
REPO_DEFAULTS="${REPO_DEFAULTS:-}"
OVERLAY=""
PATCH=0
EXTRA_DEFAULTS_FILES=""
PATCHES=""

while [ $# -gt 0 ]; do
  case "$1" in
    --dest) DEST="$2"; shift 2 ;;
    --job) JOB="$2"; shift 2 ;;
    --clean) CLEAN=1; shift ;;
    --defaults) EXTRA_DEFAULTS="$2"; shift 2 ;;
    --repo-defaults) REPO_DEFAULTS="$2"; shift 2 ;;
    --extra-defaults-file) EXTRA_DEFAULTS_FILES="$EXTRA_DEFAULTS_FILES $2"; shift 2 ;;
    --overlay) OVERLAY="$2"; shift 2 ;;
    --patches) PATCHES="$2"; shift 2 ;;
    --patch) PATCH=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[ -n "$DEST" ] || { echo "usage: build_matter.sh --dest <repo-build-dir> [--job name] [--clean]" >&2; exit 2; }
[ -n "$JOB" ] || JOB="$(basename "$DEST")"
BUILD_DIR="$MATTER_ROOT/${JOB}_build"
DEST_POSIX="$DEST"
case "$DEST_POSIX" in
  /mnt/*) ;;
  *) DEST_POSIX="/mnt/$(printf '%s' "$DEST_POSIX" | sed 's#^\([A-Za-z]\):#\L\1#; s#\\#/#g')" ;;
esac

echo "=== STEP=1 toolchain ==="
export IDF_CCACHE_ENABLE=1
export PIP_BREAK_SYSTEM_PACKAGES=1
# shellcheck disable=SC1091
source "$HOME/esp/v6.1.1/esp-idf/export.sh" 2>&1 | tail -2
echo "IDF_VER=$(idf.py --version 2>&1 | tail -1)"

echo "=== STEP=2 esp-matter deps (cached) ==="
bash "$MATTER_ROOT/esp-matter/install.sh" --no-host-tool --no-bootstrap >/dev/null || true
set +e
# shellcheck disable=SC1091
source "$MATTER_ROOT/esp-matter/export.sh" >/dev/null
export_rc=$?
set -e
if [ -z "${ESP_MATTER_PATH:-}" ]; then
  echo "FATAL: esp-matter export.sh did not set ESP_MATTER_PATH (rc=$export_rc)" >&2
  exit 1
fi
echo "esp-matter export ok (rc=$export_rc): ESP_MATTER_PATH=$ESP_MATTER_PATH"

echo "=== STEP=3 configure ($BUILD_DIR) ==="
if [ "$PATCH" = "1" ] && [ -n "$PATCHES" ]; then
  echo "--- apply esp-matter component patch ---"
  patch_file="$PATCHES/esp_matter_data_model.patch"
  if git -C "$MATTER_ROOT/esp-matter" apply --reverse --check "$patch_file" 2>/dev/null; then
    echo "component patch already applied"
  else
    git -C "$MATTER_ROOT/esp-matter" apply "$patch_file"
    echo "component patch applied"
  fi
fi
if [ -n "$OVERLAY" ]; then
  echo "--- overlay example sources from repo ($OVERLAY) ---"
  mkdir -p "$SRC_DIR/main/drivers"
  cp "$OVERLAY/app_main.cpp" "$SRC_DIR/main/app_main.cpp"
  cp "$OVERLAY/CMakeLists.txt" "$SRC_DIR/main/CMakeLists.txt"
  cp "$OVERLAY/app_openthread_config.h" "$SRC_DIR/main/"
  cp -R "$OVERLAY/drivers/." "$SRC_DIR/main/drivers/"
  find "$SRC_DIR/main/drivers" -maxdepth 1 -type f ! -name "*.cpp" ! -name "*.h" -delete
  cp "$OVERLAY/sdkconfig.defaults.esp32c5" "$SRC_DIR/"
  echo "overlay done: $(find "$SRC_DIR/main/drivers" -type f | wc -l) driver files"
fi
cd "$SRC_DIR"
# Each job keeps its own sdkconfig inside its build dir: s1/s2/s3 use different defaults and must
# never share $SRC_DIR/sdkconfig (lowpower-review deleted it mid-build and broke a running job).
if [ "$CLEAN" = "1" ]; then
  rm -rf "$BUILD_DIR"
  rm -f "$SRC_DIR/sdkconfig"
fi
BUILD_SDKCONFIG="$BUILD_DIR/sdkconfig"
DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.esp32c5"
if [ -n "$REPO_DEFAULTS" ]; then
  cp "$REPO_DEFAULTS" "$SRC_DIR/sdkconfig.defaults.repo"
  DEFAULTS="$DEFAULTS;sdkconfig.defaults.repo"
fi
# --extra-defaults-file may be repeated; each one must land in its own file, in order, because
# later files win. A single shared name silently dropped the MTD defaults when ICD was added
# (Kconfig then rejected ENABLE_ICD_SERVER and the build shipped as FTD).
EXTRA_INDEX=0
for extra_file in $EXTRA_DEFAULTS_FILES; do
  EXTRA_INDEX=$((EXTRA_INDEX + 1))
  cp "$extra_file" "$SRC_DIR/sdkconfig.defaults.extra${EXTRA_INDEX}"
  DEFAULTS="$DEFAULTS;sdkconfig.defaults.extra${EXTRA_INDEX}"
done
if [ -n "$EXTRA_DEFAULTS" ]; then DEFAULTS="$DEFAULTS;$EXTRA_DEFAULTS"; fi
if [ -f "$BUILD_DIR/CMakeCache.txt" ]; then
  echo "existing CMake build dir, skipping set-target"
else
  mkdir -p "$BUILD_DIR"
  idf.py -B "$BUILD_DIR" -D SDKCONFIG="$BUILD_SDKCONFIG" -D SDKCONFIG_DEFAULTS="$DEFAULTS" set-target esp32c5
fi

echo "=== STEP=4 build ==="
idf.py -B "$BUILD_DIR" -D SDKCONFIG="$BUILD_SDKCONFIG" build

echo "=== STEP=5 export artifacts ==="
for artifact in bootloader/bootloader.bin partition_table/partition-table.bin \
                ota_data_initial.bin sensors.bin flash_args; do
  [ -f "$BUILD_DIR/$artifact" ] || { echo "FATAL: missing $BUILD_DIR/$artifact" >&2; exit 1; }
done
mkdir -p "$DEST_POSIX/bootloader" "$DEST_POSIX/partition_table"
cp "$BUILD_DIR/bootloader/bootloader.bin" "$DEST_POSIX/bootloader/"
cp "$BUILD_DIR/partition_table/partition-table.bin" "$DEST_POSIX/partition_table/"
cp "$BUILD_DIR/ota_data_initial.bin" "$BUILD_DIR/sensors.bin" "$BUILD_DIR/flash_args" "$DEST_POSIX/"
ls -la "$DEST_POSIX" "$DEST_POSIX/bootloader" "$DEST_POSIX/partition_table"
echo "=== MATTER BUILD DONE: job=$JOB size=$(stat -c %s "$BUILD_DIR/sensors.bin") bytes ==="
