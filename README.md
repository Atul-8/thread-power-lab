# thread-power-lab — Thread Low-Power Experiments

**English** | [简体中文](README.zh-CN.md)

> On the same **XIAO ESP32-C5 + Grove BME680**, on a **pure Thread network (no Wi-Fi / no BLE)**,
> we compare the power consumption profiles of two application layers, **ESPHome (native API over Thread)** and **Matter (Matter over Thread)**,
> and provide firmware, source code, and raw data for cross-verification.

Related benchmark: [zigbee-vs-wifi-lowpower-test](https://github.com/Atul-8/zigbee-vs-wifi-lowpower-test) — Controlled Zigbee vs WiFi (ESPHome) power benchmark on Seeed XIAO ESP32-C5 + Grove BME680, 6 variants, 600 s each.

## Conclusions (finalized 2026-12-17)

| Experiment | Mode | Peak current | Floor current (p10) | Active-period average | Sleep-period average | Per-cycle average | Charge per 120 s |
|---|---|---|---|---|---|---|---|
| `pure-sleep` | Pure sleep (no wake-up) | 0.6 mA | 0.154 mA | — | 0.155 mA | **0.155 mA** | **5.2 µAh** |
| `esphome-ds-80` | ESPHome deep sleep 6+114 s / 80 MHz | 108.7 mA | 0.156 mA | 39.46 mA | 0.254 mA | **1.049 mA** | **35.0 µAh** |
| `esphome-ds-160` | ESPHome deep sleep 6+114 s / 160 MHz | 111.2 mA | 0.156 mA | 45.62 mA | 0.258 mA | **1.274 mA** | **42.5 µAh** |
| `matter-ds-80` | Matter deep sleep 7+113 s / 80 MHz | 337.1 mA | 0.154 mA | 28.74 mA | 0.160 mA | **1.932 mA** | **64.4 µAh** |
| `matter-ds-160` | Matter deep sleep 7+113 s / 160 MHz | 311.5 mA | 0.156 mA | 32.26 mA | 0.162 mA | **2.160 mA** | **72.0 µAh** |
| `esphome-online` | ESPHome online (light sleep + API) | 157.6 mA | 2.505 mA | 46.15 mA | 2.895 mA | **3.905 mA** | **130.2 µAh** |
| `matter-online` | Matter online (commissioned, subscription active) | 136.8 mA | 21.792 mA | 23.77 mA | — (no sleep period) | **23.767 mA** | **792.2 µAh** |

Metric definitions: peak = maximum `i_max` over the full window; floor = p10 of the 10 Hz bucket averages; active period = weighted average of bucket averages ≥ 10 mA;
sleep period = weighted average of bucket averages < 10 mA; per-cycle average = average current over the full window; charge per 120 s = per-cycle average × 120 s.

1. **Only chip deep sleep qualifies as low power**: the deep-sleep cells have a per-cycle average of 1.05–2.16 mA and a charge per 120 s of 35–72 µAh, with a sleep-period average of 0.155–0.162 mA,
   the same floor as the pure-sleep cell (0.155 mA / 5.2 µAh); the two cells that do not sleep are 3.9 mA and 23.8 mA;
2. **80 MHz saves 15–25% compared with 160 MHz** (ESPHome 42.5→35.0 µAh, Matter 72.0→64.4 µAh);
3. **Matter costs about 1.7 times as much as ESPHome per wake-up** (64.4 vs 35.0 µAh),
   the difference lies in full-device startup + Thread re-attach + multiple CASE round trips;
4. **The peak does not represent power consumption**: the Matter peak of 311–337 mA is higher than ESPHome's 109–111 mA, yet the charge per cycle differs by a factor of only 1.7.

Complete method and data: [`results/README.en.md`](results/README.en.md) | Experiment definitions: [`docs/EXPERIMENTS.en.md`](docs/EXPERIMENTS.en.md) | Firmware: [`firmware/`](firmware/README.en.md).

> **For reference only**: this is a controlled comparison experiment (same board / same network / same meter / same 1800 s window), not a product-level power consumption ceiling.
> A real project can push it even lower: ① lengthen the sleep period (temperature and humidity do not need a 120 s interval; 5–15 min can dilute the wake-up energy severalfold);
> ② optimize the hardware and battery-side power supply (LDO quiescent current, pull-ups, indicator LEDs, and other peripheral losses all contribute to the deep-sleep floor); ③ use a PMIC with buck-boost to
> make full use of the battery discharge range (commonly squeezing out an additional 10–25% of capacity). See [`results/README.en.md`](results/README.en.md) §5 for details.


## Hardware and topology

```
C5 (DUT) ──802.15.4/Thread──> HAOS host (OpenThread Border Router) ──IPv6──> HA integration
   │
   └── IoT Power CC current meter (USB-C pass-through: powered and measured via Type-C, 10 kHz raw → 10 Hz archive)
```

**Capture path (important)**: current is measured by **connecting directly in series through the board's own USB Type-C port**—host computer USB-C → IoT Power CC (USB-C pass-through current meter) → XIAO ESP32-C5 Type-C port. The board is powered and measured through this port, **without going through header pins / DuPont wires / an external voltage regulator module**, avoiding errors from lead resistance and extra load.


| Role | Description |
| --- | --- |
| XIAO ESP32-C5 (rev v1.0) | Device under test, 802.15.4 |
| HAOS | Core 2026.12.x, OTBR add-on, network `<thread-network>`, channel 15 |
| IoT Power CC | 10 kHz raw → 10 Hz average → timestamped CSV |

## 7 experiments (all measured)

| # | Experiment | Mode |
|---|---|---|
| 1 | `esphome-online` | ESPHome light sleep + API online (MTD, poll 120 s) |
| 2 | `matter-online` | Matter commissioned, subscription active |
| 3 | `esphome-ds-160` | ESPHome deep sleep: 6 s awake + 114 s asleep, 160 MHz |
| 4 | `esphome-ds-80` | ESPHome deep sleep: 6 s awake + 114 s asleep, 80 MHz |
| 5 | `matter-ds-160` | Matter chip deep sleep: 7 s awake + 113 s asleep, 160 MHz |
| 6 | `matter-ds-80` | Matter chip deep sleep: 7 s awake + 113 s asleep, 80 MHz |
| 7 | `pure-sleep` | No further wake-up after wake-up (pure-sleep floor) |

## Directory layout (unified management)

```
docs/          single documentation root: EXPERIMENTS (experiment definitions / builds / variable control), HARDWARE-PROBE,
               LOWPOWER-SOURCES; index at docs/README.md
results/       single data root: README (results table / method / conclusions / limitations), manifest.json, metrics.json,
               csv/<experiment>.csv (10 Hz power consumption table), state/<experiment>.json (segmented-capture state)
firmware/      single firmware root: 7 firmware source sets + bootloader/partition table/flash_args (application images app.bin / sensors.bin not included; rebuild with your own Thread dataset); manifest at firmware/index.json
experiments/   single build input root: ESPHome YAML (4 cells + 2 control cells), Matter C++ overlay (3 sets)
tools/         bench (capture daemon / export / summary), capture (gate), analysis, build, ha, c5ops, s3-reset, power-bench
```

## Reproduction

1. Build: all in WSL `Ubuntu_26.04__CompileWork` (ESP-IDF v6.1.1 / ESPHome 2026.11.3);
2. Flashing/capture: see the `flash_args` and commands in the delivery package README;
3. Data: `csv/<experiment>.csv` (10 Hz, date/clock/t_s/v_avg/i_avg/p_avg).

## Known limitations

- Archive at 10 Hz (the 100 Hz path is unstable on the current meter);
- The delivery package uses 15×120 s continuous segmented stitching (the meter went offline 5 times that day; segmentation + retry ensures that no full segment is lost);
- During deep sleep, Matter appears offline to HA (subscriptions do not survive a restart); this is an inherent trade-off of chip deep sleep. Resolving it requires ICD (not enabled).

## Acknowledgements and Third-Party Code

This project references and integrates several third-party projects and public documents. The complete source, path, and license list is in [ATTRIBUTION.en.md](ATTRIBUTION.en.md).

- [ESPHome](https://github.com/esphome/esphome/tree/2026.11.3): BME680 component and build tooling; the ESPHome BME680 C++ driver is **GPL-3.0**.
- [ESP-IDF](https://github.com/espressif/esp-idf), [OpenThread](https://github.com/openthread/openthread), [esp-matter](https://github.com/espressif/esp-matter), [Matter SDK/connectedhomeip](https://github.com/project-chip/connectedhomeip): build environment, Thread stack, and Matter overlay foundations.
- [IoT Power CC host](tools/power-bench/vendor/iotpower_cc_host/README.en.md): vendored MIT host-side application for current capture and protocol decoding.
- [zigbee-vs-wifi-lowpower-test](https://github.com/Atul-8/zigbee-vs-wifi-lowpower-test): Zigbee vs WiFi controlled benchmark on the same Seeed XIAO ESP32-C5 + Grove BME680 platform.
- [Bosch BME680](https://www.bosch-sensortec.com/products/environmental-sensors/gas-sensors/bme680/): sensor/datasheet reference; this project uses the ESPHome driver implementation and does not vendor Bosch's BME68x SensorAPI.

## License

This project's own code is licensed under the MIT License; see [LICENSE](LICENSE). Third-party components retain their own licenses, including the ESPHome BME680 C++ driver distributed under GPL-3.0; see [ATTRIBUTION.en.md](ATTRIBUTION.en.md) for the full list. See the vendored IoT Power CC [NOTICE](tools/power-bench/vendor/iotpower_cc_host/NOTICE.md) for its license information.
