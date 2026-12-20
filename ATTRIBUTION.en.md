# Third-Party Code and Acknowledgements

This file lists third-party code and materials integrated into or referenced by this repository, together with their licenses. The project's own code is licensed under the MIT License; see [LICENSE](LICENSE).

## 1. Third-Party Code Included in This Repository

| Project / files | Location | License | Source and notes |
| --- | --- | --- | --- |
| ESPHome BME680 component (`bme680.cpp`, `bme680.h`, `bme680_sensor.py.reference`) | `experiments/matter-common/app-s2/drivers/esphome_bme680/`, `experiments/matter-common/app-s2-ds/drivers/esphome_bme680/`, `experiments/matter-common/app-s3-ds/drivers/esphome_bme680/` | C++ runtime files: GPL-3.0; Python reference file: MIT | From ESPHome 2026.11.3 [esphome/components/bme680](https://github.com/esphome/esphome/tree/2026.11.3/esphome/components/bme680); upstream license at [ESPHome LICENSE](https://github.com/esphome/esphome/blob/2026.11.3/LICENSE). |
| IoT Power CC host | `tools/power-bench/vendor/iotpower_cc_host/` | MIT | Upstream `iotpower_cc_host` checkout, commit `420326742e6de1dcbd72e2bbe3d7bb7c44568cca`; local changes in [NOTICE.md](tools/power-bench/vendor/iotpower_cc_host/NOTICE.md), documentation in [vendor README.en.md](tools/power-bench/vendor/iotpower_cc_host/README.en.md). |

The local `drivers/bme680_sensor.cpp` adapter and `drivers/esphome_shim/` compatibility layer are this project's own MIT code; they call the GPL-3.0 ESPHome component. The ESPHome C++ files remain GPL-3.0.

## 2. Reference and Adapted Projects

| Project / code | Location | License | Source and notes |
| --- | --- | --- | --- |
| esp-matter `examples/sensors` | `experiments/matter-common/app-*/app_main.cpp`, `app_openthread_config.h`; `firmware/matter-*/source/app_main.cpp`, `app_openthread_config.h` | Public Domain / CC0 (per file headers); esp-matter project: Apache-2.0 | From [esp-matter](https://github.com/espressif/esp-matter) v1.6.1; the Matter overlay replaces `examples/sensors/main`; `app_main.cpp` also copies API signatures from `libesp_matter.a`. |
| ESP-IDF `examples/system/console` | `tools/s3-reset/main/main.c` | CC0 / Public Domain (per file header); ESP-IDF project: Apache-2.0 | Based on the console example in [ESP-IDF](https://github.com/espressif/esp-idf). |
| ESPHome OpenThread component | Documentation and implementation reference | C++ runtime GPL-3.0 / Python MIT | Reference for the official Thread sleep path (`device_type: MTD`, `poll_period`); see [ESPHome OpenThread](https://esphome.io/components/openthread/). |
| Atul-8/zigbee-vs-wifi-lowpower-test | — | MIT | Prior Zigbee vs WiFi controlled benchmark on the same Seeed XIAO ESP32-C5 + Grove BME680 platform; referenced for controlled-comparison design, variant naming, and documentation structure; **no wholesale code copying is claimed**. See [repository](https://github.com/Atul-8/zigbee-vs-wifi-lowpower-test). |
| Bosch Sensortec BME680 sensor / datasheet | — | Not distributed with this repository | The BME680 driver in this repository is the ESPHome component; Bosch's [BME68x SensorAPI](https://github.com/boschsensortec/BME68x_SensorAPI) is not vendored. See [Bosch BME680](https://www.bosch-sensortec.com/products/environmental-sensors/gas-sensors/bme680/). |

## 3. Upstream IoT Power CC Acknowledgements

The vendored host's [README.en.md](tools/power-bench/vendor/iotpower_cc_host/README.en.md) lists the following public references. Protocol decoding referenced protocol facts only, did not copy their source, and was independently reproduced on real hardware:

- [chenxuuu/IoT-Power-Tools](https://github.com/chenxuuu/IoT-Power-Tools) (GPL-3.0): `0xF0` on-screen resource-monitor frame format.
- [openLuat/iot-power](https://gitee.com/openLuat/iot-power) (official, suspended; read via [fork](https://gitee.com/NOP404_admin/iot-power)): dynamic-library API semantics.
- [y5000/IoT-Power-CC-SDK](https://github.com/y5000/IoT-Power-CC-SDK), [lurenjiamax/iotpower-cc-lib](https://github.com/lurenjiamax/iotpower-cc-lib): secondhand descriptions of frame layout and command types.

## 4. Build and Test Tools

| Tool | Version / purpose | License | Upstream |
| --- | --- | --- | --- |
| ESPHome | 2026.11.3; builds ESPHome firmware and the BME680 dependency | C++ runtime GPL-3.0 / Python MIT | [esphome/esphome](https://github.com/esphome/esphome/tree/2026.11.3) |
| ESP-IDF | 6.1.1; builds Matter firmware | Apache-2.0 | [espressif/esp-idf](https://github.com/espressif/esp-idf) |
| OpenThread | Thread protocol stack | BSD-3-Clause | [openthread/openthread](https://github.com/openthread/openthread) |
| esp-matter v1.6.1 + Matter SDK/connectedhomeip | Matter application and protocol stack | Apache-2.0 | [esp-matter](https://github.com/espressif/esp-matter), [connectedhomeip](https://github.com/project-chip/connectedhomeip) |
| Python dependencies | See [requirements.txt](requirements.txt) and [tools/power-bench/pyproject.toml](tools/power-bench/pyproject.toml) | Per-package licenses (not enumerated here) | — |

## 5. Notes

- This project's own code is licensed under the MIT License; see [LICENSE](LICENSE).
- Third-party components retain their own licenses; the repository's MIT License does not cover third-party code.
- The ESPHome BME680 C++ files (`bme680.cpp`, `bme680.h`) are **GPL-3.0, NOT MIT**; see the upstream [ESPHome LICENSE](https://github.com/esphome/esphome/blob/2026.11.3/LICENSE).
- The IoT Power CC host license and local patch record are in its [NOTICE.md](tools/power-bench/vendor/iotpower_cc_host/NOTICE.md) and [README.en.md](tools/power-bench/vendor/iotpower_cc_host/README.en.md).
