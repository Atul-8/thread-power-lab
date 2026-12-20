# EXPERIMENTS — 7 个实验的定义与构建方法

结果见 [`../results/README.md`](../results/README.md)；固件见 [`../firmware/`](../firmware/README.md)。

## 1. 实验矩阵

| # | 实验 | 形态 | 唤醒窗 | CPU | 源工程 | 固件 |
|---|---|---|---|---|---|---|
| 1 | `esphome-online` | ESPHome light sleep + native API，MTD，poll 120 s | 不睡 | 160 MHz | `experiments/esphome-d-mtd160-p1s/` | `firmware/esphome-online/` |
| 2 | `matter-online` | Matter 已配网、订阅活跃（无 ICD） | 不睡 | 160 MHz | `experiments/matter-common/app-s2/` | `firmware/matter-online/` |
| 3 | `esphome-ds-160` | ESPHome `deep_sleep` | 6 s 醒 + 114 s 睡 | 160 MHz | `experiments/esphome-deep-sleep-120s/` | `firmware/esphome-ds-160/` |
| 4 | `esphome-ds-80` | ESPHome `deep_sleep` | 6 s 醒 + 114 s 睡 | 80 MHz | `experiments/esphome-deep-sleep-80mhz/` | `firmware/esphome-ds-80/` |
| 5 | `matter-ds-160` | Matter 芯片深睡 | 7 s 醒 + 113 s 睡 | 160 MHz | `experiments/matter-common/app-s2-ds/` | `firmware/matter-ds-160/` |
| 6 | `matter-ds-80` | Matter 芯片深睡 | 7 s 醒 + 113 s 睡 | 80 MHz | `experiments/matter-common/app-s3-ds/` | `firmware/matter-ds-80/` |
| 7 | `pure-sleep` | ESPHome 唤醒后不再唤醒 | sleep 3600 s | 160 MHz | `experiments/esphome-pure-sleep/` | `firmware/pure-sleep/` |

另有 2 个**对照格**（不进交付表，只用于解释「为什么 light sleep 不省电」）：
`experiments/esphome-lightsleep-noiot/`（无 OT 组件仍 3.09 mA）、`experiments/esphome-mtd-nodapi-120s/`（去 API/mDNS 仍 4.10 mA）。

## 2. 构建方法

**ESPHome 系**（`esphome-d-mtd160-p1s` / `esphome-deep-sleep-120s` / `esphome-deep-sleep-80mhz` / `esphome-pure-sleep`）：

- `base.yaml` 定硬件与节拍，`project.yaml` 定板型与编译选项；
- `deep_sleep` 控唤醒窗（`run_duration` / `sleep_duration`）；
- `openthread` 控 `poll_period / dataset / output_power`；
- `esp32.framework.sdkconfig_options` 控 PM 六开关（`CONFIG_PM_ENABLE`、`CONFIG_FREERTOS_USE_TICKLESS_IDLE` 等）与 CPU 频率；
- 编译：WSL `Ubuntu_26.04__CompileWork`（ESP-IDF v6.1.1）+ `esphome compile`，产物 `firmware.factory.bin`。

**Matter 系**（`matter-common/app-s2` / `app-s2-ds` / `app-s3-ds`）：

- C++ 覆盖层替换 esp-matter `examples/sensors/main`（`--overlay`）；
- 启动后按 `Server::GetInstance().GetFabricTable().FabricCount()` 决定：未配网 → `rx-on + poll 1 s`（让 PASE 完成）；
  已配网 → sleepy（`mRxOnWhenIdle=false` + `otLinkSetPollPeriod(120000)`），唤醒窗到期 `esp_deep_sleep_start()`；
- `sdkconfig.defaults.{repo,mtd,pm,noble}` 叠加控制 PM / MTD / 无 BLE / 无 Wi-Fi；
- 编译：`tools/build/build_matter_s2ds.sh`（160 MHz）/ `build_matter_s3ds.sh`（80 MHz），产物 `sensors.bin`。

## 3. 单变量控制

| 类别 | 内容 |
|---|---|
| 允许变 | CPU 频率（160 / 80 MHz）、唤醒窗长度、是否深睡、是否存在 API/订阅 |
| 恒定 | data poll **120 s**、上报 **120 s**、txpower **0 dBm**、同一 Thread dataset（`<thread-network>`）、供电 **5 V**、归档 **10 Hz**、同一位置与天线 |
| 显式核验 | 160 vs 80 MHz 两两 diff：ESPHome 仅差 `pm_config.max/min_freq_mhz` 与 `CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ`；Matter 仅差 `pm_config` |

## 4. 唤醒窗的确定方式（压到失败再回退）

| 栈 | 试过 | 失败点 | 定稿 |
|---|---|---|---|
| ESPHome | 15 / 8 / 6 / 4 s | 4 s：设备醒了但 API 上报未完成（HA 数据停在 507 s 前） | **6 s** |
| Matter | 10 / 7 / 6 / 5 / 4 s | 6 s：无 `Sigma1/ReportData`（7.4 s 已睡）；4 s 同样失败 | **7 s**（`ReportData` 在 7.61 s 完成） |

判据是**串口证据**（ESPHome 看 API 上报日志，Matter 看 `CASE_Sigma1 → Sigma2Resume → ReportData`），不是猜。
