# results — Measurement Data (Single Data Root)

This directory is the **single** storage location for measurement data in this repository: the raw power-consumption tables, metadata, and six-metric summaries for the 7 experiments.
See [`../docs/EXPERIMENTS.en.md`](../docs/EXPERIMENTS.en.md) for method and variable control, and [`../firmware/`](../firmware/README.en.md) for firmware.

## Contents

```
results/
├── README.md          this file: results table + capture method + definitions + limitations
├── manifest.json      per-cell session, window length, average and extremes (written automatically during capture)
├── metrics.json       raw values of the six metrics (peak / floor / active / sleep / per-cycle / charge per cycle)
├── csv/<experiment>.csv      10 Hz power consumption table (time, elapsed_s, v_avg, i_avg, i_max, p_avg, samples …)
└── state/<experiment>.json   segmented-capture state (completed segments, accumulated duration), basis for resuming
```

Recompute the six metrics: `python tools/bench/metrics_table.py`

## 1. Capture Method and Precision (Measured Basis)

- **Board under test**: Seeed XIAO ESP32-C5 (ESP32-C5: RISC-V single core + LP core, with integrated Wi-Fi 6 / BLE 5 / IEEE 802.15.4).
  This experiment uses only **802.15.4 / Thread**: the ESPHome side has no Wi-Fi/Bluetooth components; the Matter side has `CONFIG_ENABLE_CHIPOBLE=n`,
  `CONFIG_ENABLE_WIFI_STATION=n`; both sides have `CONFIG_BT_ENABLED=n`.
- **Sensor**: Grove BME680 (I2C, GPIO9/10; forced 8X/4X/4X, IIR 3X, heater 320 °C / 150 ms).
- **Current meter**: AirM2M **IoT Power CC**, 10 kHz sampling (12-bit ADC, auto-ranging),
  raw stream archived at **10 Hz** (average of 1000 samples per bucket, with in-bucket `i_max` stored separately).
- **Capture path**: current is measured with the board's **USB Type-C port connected directly in series**—host computer USB-C → IoT Power CC (USB-C pass-through meter) →
  XIAO ESP32-C5 Type-C port; the board is powered and measured through this port, without going through header pins / DuPont wires / an external regulator, avoiding lead resistance and extra load.

| Item | Measured | Meaning |
|---|---|---|
| Sleep steady state | 0.155–0.157 mA, repeatability ±0.002 mA | Deep-sleep cells and the pure-sleep cell agree; this can determine "whether it is truly asleep" |
| Power supply | 5.000 V (p10 4.99 / p90 5.01), gate ±0.2 V | The same power path for all cells |
| Resolution | 10 Hz bucket = 10 ms | Suitable for mA-level averages and µAh/cycle; **not suitable** for resolving differences <10 µA |
| Peak | In-bucket `i_max` | Can only serve as a peak **lower bound** (10 ms buckets cut off narrower spikes) |

- **Window**: 60 s warmup + 1800 s = 15 cycles of 120 s.
- **Segments**: the meter's USB dropped out intermittently that day, so 15×120 s continuous segments were used (no gap between segments, the device cycle is not reset),
  each segment is retried 3 times and written to disk immediately (`state/<experiment>.json`); an interruption loses only the current 120 s, and each cell takes about 31 minutes.

## 2. Results (15×120 s ≈1800 s per cell, 10 Hz)

| Experiment | Mode | Peak current | Floor current (p10) | Active-period average | Sleep-period average | Per-cycle average | Charge per 120 s |
|---|---|---|---|---|---|---|---|
| `pure-sleep` | Pure sleep (no wake-up) | 0.6 mA | 0.154 mA | — | 0.155 mA | **0.155 mA** | **5.2 µAh** |
| `esphome-ds-80` | ESPHome deep sleep 6+114 s / 80 MHz | 108.7 mA | 0.156 mA | 39.46 mA | 0.254 mA | **1.049 mA** | **35.0 µAh** |
| `esphome-ds-160` | ESPHome deep sleep 6+114 s / 160 MHz | 111.2 mA | 0.156 mA | 45.62 mA | 0.258 mA | **1.274 mA** | **42.5 µAh** |
| `matter-ds-80` | Matter deep sleep 7+113 s / 80 MHz | 337.1 mA | 0.154 mA | 28.74 mA | 0.160 mA | **1.932 mA** | **64.4 µAh** |
| `matter-ds-160` | Matter deep sleep 7+113 s / 160 MHz | 311.5 mA | 0.156 mA | 32.26 mA | 0.162 mA | **2.160 mA** | **72.0 µAh** |
| `esphome-online` | ESPHome online (light sleep + API) | 157.6 mA | 2.505 mA | 46.15 mA | 2.895 mA | **3.905 mA** | **130.2 µAh** |
| `matter-online` | Matter online (commissioned, subscription active) | 136.8 mA | 21.792 mA | 23.77 mA | — (no sleep period) | **23.767 mA** | **792.2 µAh** |

Metric definitions: peak = maximum `i_max` over the full window; floor = p10 of the 10 Hz bucket averages (the raw per-sample `i_min` is always 0 due to meter noise and is not used as a metric);
active period = weighted average of bucket averages ≥ 10 mA; sleep period = weighted average of bucket averages < 10 mA;
per-cycle average = average current over the full window; charge per 120 s = per-cycle average × 120 s.
The 10 mA threshold is based on a three-order-of-magnitude gap between the sleep floor of 0.155 mA and wake-up currents of 30–340 mA.

## 3. Conclusions

1. **Only chip deep sleep qualifies as low power**: the deep-sleep cells have a per-cycle average of 1.05–2.16 mA and a charge per 120 s of 35–72 µAh, with a sleep-period average of 0.155–0.162 mA,
   the same floor as the pure-sleep cell (0.155 mA / 5.2 µAh); the two cells that do not sleep are 3.9 mA and 23.8 mA.
2. **80 MHz saves 15–25% compared with 160 MHz** (ESPHome 42.5→35.0 µAh, Matter 72.0→64.4 µAh).
3. **Matter costs about 1.7 times as much as ESPHome per wake-up** (64.4 vs 35.0 µAh): each Matter wake-up requires full-device startup + Thread re-attach
   + multiple CASE round trips before it sends `ReportData`; ESPHome connects actively to the API and then pushes immediately.
4. **The peak does not represent power consumption**: the Matter peak of 311–337 mA is higher than ESPHome's 109–111 mA, but the charge per cycle differs by only a factor of 1.7;
   power consumption is determined by the charge per cycle.
5. During deep sleep, Matter appears offline to HA (subscriptions do not survive a restart); being reachable while asleep requires implementing ICD (not enabled in this repository).

## 5. Summary and Boundaries (For Reference Only)

**This is a controlled comparison experiment, not a product-level power consumption ceiling.** The conclusions hold only under the conditions "same XIAO ESP32-C5, same Thread network,
same IoT Power CC, same 1800 s window"; changing the board, the power supply, or the reporting period will change the results.

Conversion reference (based on measured per-cycle charge): 200 mAh battery, average 1.05 mA (ESPHome deep sleep 80 MHz) ≈ 8 days;
average 1.93 mA (Matter deep sleep 80 MHz) ≈ 4.3 days; pure-sleep floor 0.155 mA ≈ 54 days. A real project can reduce this further:

1. **Lengthen the sleep period**: this experiment fixes 120 s for "comparability", while slow variables such as temperature and humidity do not need anything like this frequency.
   Moving the report/wake-up period to 5–15 min dilutes the wake-up energy by 2.5–7.5 times—based on measured values (floor 0.155 mA + 35 µAh per wake-up)
   it is estimated that a 5 min period averages about 0.16–0.20 mA, and battery life can reach several months. **(Inference; must be confirmed by measurement at the target period)**
2. **Optimize the hardware and battery-side power supply**: the deep-sleep floor is not the same as the chip floor. On-board LDO quiescent current, sensor pull-ups, indicator LEDs,
   Flash standby, and protection circuits all contribute to the 0.155 mA figure; reducing peripheral quiescent losses to 10–20 µA can still lower the deep-sleep case significantly.
   **(Inference; each item must be measured against the schematic)**
3. **Use a PMIC with buck-boost**: supplying the 3.0–4.2 V battery directly through an LDO across the whole range wastes energy in the high-voltage region; buck-boost
   flattens the discharge curve and makes full use of the battery charge, commonly squeezing out an additional 10–25% of usable capacity. **(Inference; requires part selection and measurement)**

This experiment **does not cover**: the BLE commissioning process, Wi-Fi scenarios, power consumption during OTA, high/low temperatures, battery aging, and self-discharge.

## 6. Limitations

1. Archive at 10 Hz (the 100 Hz path is unstable on the current meter); the wake-up duration is at the lower limit of the 10 ms bucket;
2. Segmented concatenation rather than a single 1800 s capture (the meter went offline 5 times that day); there is no gap between segments, but a <1 s stitching gap may exist at the boundaries;
3. During `matter-ds-80` capture, automatic commissioning reported failure, but the fabric was retained and the device had joined the network (the peak current being on the same order of magnitude as `matter-ds-160` can support this);
4. The peak is the maximum within a 10 ms bucket; the true spike may be higher.
