#!/usr/bin/env bash
set -euo pipefail

readonly ARDUINO_COMMIT="bc8ab15634eb0402d39e1e259a5a4a29be3e6e1c"
readonly IDF_COMMIT="051e4c4eb20346e043cdd47bc388fde75ff8af63"
readonly TINYUSB_COMMIT="a3220c47ede155fd49358f359f35d3c72ffa3a80"

clone_exact() {
  local repository="$1"
  local commit="$2"
  local destination="$3"
  git init -q "$destination"
  git -C "$destination" remote add origin "$repository"
  git -C "$destination" fetch --depth 1 origin "$commit"
  git -C "$destination" checkout -q --detach FETCH_HEAD
  test "$(git -C "$destination" rev-parse HEAD)" = "$commit"
}

test "$(git rev-parse HEAD)" = \
  "ff697f87b1d25acb8bbb906788e22d25f52a7c0c"
test -f configs/defconfig.opensmarttimer
# dependencies.lock is optional only for the first build of a new profile.

clone_exact "https://github.com/espressif/arduino-esp32.git" \
  "$ARDUINO_COMMIT" components/arduino
git -C components/arduino apply \
  ../../framework-inputs/arduino-component.patch

mkdir -p components/arduino_tinyusb
clone_exact "https://github.com/hathach/tinyusb.git" \
  "$TINYUSB_COMMIT" components/arduino_tinyusb/tinyusb

clone_exact "https://github.com/espressif/esp-idf.git" \
  "$IDF_COMMIT" esp-idf
# The upstream package-manifest generator calls `git describe --all` and
# rejects a detached commit with no local ref. This branch points only at the
# already-verified commit; it is never fetched or advanced.
git -C esp-idf branch release/v6.1 "$IDF_COMMIT"
git -C esp-idf submodule update --init --recursive --depth 1
./esp-idf/install.sh >/dev/null
source ./esp-idf/export.sh >/dev/null

export IDF_COMPONENT_OVERWRITE_MANAGED_COMPONENTS=1
export LC_ALL=C
export TZ=UTC
# -D none: the builder appends its debug profile after ours, and "default"
# would raise the IDF log level to ERROR and link every ESP_LOGE string.
./build.sh -s -n -D none -t esp32c3 opensmarttimer

test -f out/tools/esp32-arduino-libs/package.json
test -f out/tools/esp32-arduino-libs/esp32c3/sdkconfig
test -f out/tools/esp32-arduino-libs/esp32c3/dependencies.lock
