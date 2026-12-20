# 第三方代码与致谢

本文件列出本仓库中集成或参考的第三方代码与资料及其许可证。本项目自有代码采用 MIT License，见 [LICENSE](LICENSE)。

## 1. 仓库内集成的第三方代码

| 项目 / 文件 | 位置 | 许可证 | 来源与说明 |
| --- | --- | --- | --- |
| ESPHome BME680 component（`bme680.cpp`、`bme680.h`、`bme680_sensor.py.reference`） | `experiments/matter-common/app-s2/drivers/esphome_bme680/`、`experiments/matter-common/app-s2-ds/drivers/esphome_bme680/`、`experiments/matter-common/app-s3-ds/drivers/esphome_bme680/` | C++ 运行时文件：GPL-3.0；Python 参考文件：MIT | 来自 ESPHome 2026.11.3 的 [esphome/components/bme680](https://github.com/esphome/esphome/tree/2026.11.3/esphome/components/bme680)；上游许可证见 [ESPHome LICENSE](https://github.com/esphome/esphome/blob/2026.11.3/LICENSE)。 |
| IoT Power CC host | `tools/power-bench/vendor/iotpower_cc_host/` | MIT | 上游 `iotpower_cc_host` checkout，commit `420326742e6de1dcbd72e2bbe3d7bb7c44568cca`；本地改动见 [NOTICE.md](tools/power-bench/vendor/iotpower_cc_host/NOTICE.md)，说明见 [vendor README.md](tools/power-bench/vendor/iotpower_cc_host/README.md)。 |

本地 `drivers/bme680_sensor.cpp` 适配器与 `drivers/esphome_shim/` 兼容层是本项目自有的 MIT 代码，它们调用上述 GPL-3.0 ESPHome 组件；ESPHome 的 C++ 文件仍为 GPL-3.0。

## 2. 参考与改编的项目

| 项目 / 代码 | 位置 | 许可证 | 来源与说明 |
| --- | --- | --- | --- |
| esp-matter `examples/sensors` | `experiments/matter-common/app-*/app_main.cpp`、`app_openthread_config.h`；`firmware/matter-*/source/app_main.cpp`、`app_openthread_config.h` | Public Domain / CC0（按各文件头声明）；esp-matter 项目整体为 Apache-2.0 | 来自 [esp-matter](https://github.com/espressif/esp-matter) v1.6.1；Matter 覆盖层替换 `examples/sensors/main`；`app_main.cpp` 还从 `libesp_matter.a` 复制了 API 签名。 |
| ESP-IDF `examples/system/console` | `tools/s3-reset/main/main.c` | CC0 / Public Domain（按文件头声明）；ESP-IDF 项目整体为 Apache-2.0 | 基于 [ESP-IDF](https://github.com/espressif/esp-idf) 的 console 示例。 |
| ESPHome OpenThread component | 文档与实现参考 | C++ 运行时 GPL-3.0 / Python MIT | 官方 Thread 休眠路径（`device_type: MTD`、`poll_period`）的参考实现；见 [ESPHome OpenThread](https://esphome.io/components/openthread/)。 |
| Atul-8/zigbee-vs-wifi-lowpower-test | — | MIT | 同一 Seeed XIAO ESP32-C5 + Grove BME680 平台上的先行 Zigbee vs WiFi 受控基准；参考其受控对比设计、变体命名与文档结构，**不主张整体代码复制**。见 [仓库](https://github.com/Atul-8/zigbee-vs-wifi-lowpower-test)。 |
| Bosch Sensortec BME680 传感器/数据手册 | — | 未随本仓库分发 | 本仓库的 BME680 驱动使用 ESPHome 组件；Bosch 的 [BME68x SensorAPI](https://github.com/boschsensortec/BME68x_SensorAPI) 未内置。见 [Bosch BME680](https://www.bosch-sensortec.com/products/environmental-sensors/gas-sensors/bme680/)。 |

## 3. 随附 IoT Power CC host 的上游致谢

随附的上位机 [README.md](tools/power-bench/vendor/iotpower_cc_host/README.md) 记录了对以下公开资料的参考；协议解码只借鉴协议事实，未复制其源码，并在真机独立复现：

- [chenxuuu/IoT-Power-Tools](https://github.com/chenxuuu/IoT-Power-Tools)（GPL-3.0）：屏幕 `0xF0` 资源监控帧格式。
- [openLuat/iot-power](https://gitee.com/openLuat/iot-power)（官方，已暂停；经 [fork](https://gitee.com/NOP404_admin/iot-power) 读取）：动态库 API 语义。
- [y5000/IoT-Power-CC-SDK](https://github.com/y5000/IoT-Power-CC-SDK)、[lurenjiamax/iotpower-cc-lib](https://github.com/lurenjiamax/iotpower-cc-lib)：帧布局与命令类型的二手描述。

## 4. 构建与测试工具

| 工具 | 版本 / 用途 | 许可证 | 上游链接 |
| --- | --- | --- | --- |
| ESPHome | 2026.11.3；构建 ESPHome 固件与 BME680 依赖 | C++ 运行时 GPL-3.0 / Python MIT | [esphome/esphome](https://github.com/esphome/esphome/tree/2026.11.3) |
| ESP-IDF | 6.1.1；构建 Matter 固件 | Apache-2.0 | [espressif/esp-idf](https://github.com/espressif/esp-idf) |
| OpenThread | Thread 协议栈 | BSD-3-Clause | [openthread/openthread](https://github.com/openthread/openthread) |
| esp-matter v1.6.1 + Matter SDK/connectedhomeip | Matter 应用与协议栈 | Apache-2.0 | [esp-matter](https://github.com/espressif/esp-matter)、[connectedhomeip](https://github.com/project-chip/connectedhomeip) |
| Python 依赖 | 见 [requirements.txt](requirements.txt) 与 [tools/power-bench/pyproject.toml](tools/power-bench/pyproject.toml) | 各包各自许可（不逐一列出） | — |

## 5. 说明

- 本项目自有代码采用 MIT License，见 [LICENSE](LICENSE)。
- 第三方组件保留其各自许可证；本仓库的 MIT 许可证不覆盖第三方代码。
- ESPHome BME680 的 C++ 文件（`bme680.cpp`、`bme680.h`）为 **GPL-3.0，不是 MIT**；上游许可证见 [ESPHome LICENSE](https://github.com/esphome/esphome/blob/2026.11.3/LICENSE)。
- IoT Power CC host 的许可证与本地补丁记录见其 [NOTICE.md](tools/power-bench/vendor/iotpower_cc_host/NOTICE.md) 与 [README.md](tools/power-bench/vendor/iotpower_cc_host/README.md)。
