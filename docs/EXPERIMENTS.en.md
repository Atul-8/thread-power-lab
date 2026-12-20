# EXPERIMENTS — Definitions and Build Methods for the 7 Experiments

Results are in [`../results/README.en.md`](../results/README.en.md); firmware is in [`../firmware/`](../firmware/README.en.md).

## 1. Experiment Matrix

| # | Experiment | Mode | Wake window | CPU | Source project | Firmware |
|---|---|---|---|---|---|---|
| 1 | `esphome-online` | ESPHome light sleep + native API, MTD, poll 120 s | No sleep | 160 MHz | `experiments/esphome-d-mtd160-p1s/` | `firmware/esphome-online/` |
| 2 | `matter-online` | Matter commissioned, subscription active (no ICD) | No sleep | 160 MHz | `experiments/matter-common/app-s2/` | `firmware/matter-online/` |
| 3 | `esphome-ds-160` | ESPHome `deep_sleep` | 6 s awake + 114 s asleep | 160 MHz | `experiments/esphome-deep-sleep-120s/` | `firmware/esphome-ds-160/` |
| 4 | `esphome-ds-80` | ESPHome `deep_sleep` | 6 s awake + 114 s asleep | 80 MHz | `experiments/esphome-deep-sleep-80mhz/` | `firmware/esphome-ds-80/` |
| 5 | `matter-ds-160` | Matter chip deep sleep | 7 s awake + 113 s asleep | 160 MHz | `experiments/matter-common/app-s2-ds/` | `firmware/matter-ds-160/` |
| 6 | `matter-ds-80` | Matter chip deep sleep | 7 s awake + 113 s asleep | 80 MHz | `experiments/matter-common/app-s3-ds/` | `firmware/matter-ds-80/` |
| 7 | `pure-sleep` | ESPHome: no further wake-up after wake-up | sleep 3600 s | 160 MHz | `experiments/esphome-pure-sleep/` | `firmware/pure-sleep/` |

There are also 2 **control cells** (not included in the delivery table; used only to explain "why light sleep does not save power"):
`experiments/esphome-lightsleep-noiot/` (still 3.09 mA without the OT component), `experiments/esphome-mtd-nodapi-120s/` (still 4.10 mA after removing the API/mDNS).

## 2. Build Methods

**ESPHome family** (`esphome-d-mtd160-p1s` / `esphome-deep-sleep-120s` / `esphome-deep-sleep-80mhz` / `esphome-pure-sleep`):

- `base.yaml` defines the hardware and timing, and `project.yaml` defines the board type and compile options;
- `deep_sleep` controls the wake window (`run_duration` / `sleep_duration`);
- `openthread` controls `poll_period / dataset / output_power`;
- `esp32.framework.sdkconfig_options` controls the six PM switches (`CONFIG_PM_ENABLE`, `CONFIG_FREERTOS_USE_TICKLESS_IDLE`, etc.) and the CPU frequency;
- Build: WSL `Ubuntu_26.04__CompileWork` (ESP-IDF v6.1.1) + `esphome compile`; artifact `firmware.factory.bin`.

**Matter family** (`matter-common/app-s2` / `app-s2-ds` / `app-s3-ds`):

- A C++ overlay replaces esp-matter `examples/sensors/main` (`--overlay`);
- After startup, it decides based on `Server::GetInstance().GetFabricTable().FabricCount()`: not commissioned → `rx-on + poll 1 s` (to let PASE complete);
  commissioned → sleepy (`mRxOnWhenIdle=false` + `otLinkSetPollPeriod(120000)`), and calls `esp_deep_sleep_start()` when the wake window expires;
- `sdkconfig.defaults.{repo,mtd,pm,noble}` are stacked to control PM / MTD / no BLE / no Wi-Fi;
- Build: `tools/build/build_matter_s2ds.sh` (160 MHz) / `build_matter_s3ds.sh` (80 MHz); artifact `sensors.bin`.

## 3. Single-Variable Control

| Category | Content |
|---|---|
| Allowed to vary | CPU frequency (160 / 80 MHz), wake window length, deep sleep on/off, presence of API/subscription |
| Constant | data poll **120 s**, report **120 s**, txpower **0 dBm**, the same Thread dataset (`<thread-network>`), power supply **5 V**, archive **10 Hz**, same location and antenna |
| Explicitly verified | Pairwise diff for 160 vs 80 MHz: ESPHome differs only in `pm_config.max/min_freq_mhz` and `CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ`; Matter differs only in `pm_config` |

## 4. How the Wake Window Was Determined (Push Until Failure, Then Back Off)

| Stack | Tried | Failure point | Final |
|---|---|---|---|
| ESPHome | 15 / 8 / 6 / 4 s | 4 s: the device woke but the API report did not complete (HA data stopped 507 s earlier) | **6 s** |
| Matter | 10 / 7 / 6 / 5 / 4 s | 6 s: no `Sigma1/ReportData` (asleep at 7.4 s); 4 s likewise failed | **7 s** (`ReportData` completed at 7.61 s) |

The criterion is **serial-console evidence** (for ESPHome, the API report logs; for Matter, `CASE_Sigma1 → Sigma2Resume → ReportData`), not guesswork.
