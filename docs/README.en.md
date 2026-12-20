# docs — Documentation Index (Single Documentation Root)

| Document | Contents |
|---|---|
| [`EXPERIMENTS.en.md`](EXPERIMENTS.en.md) | Definitions, build methods, and single-variable control for the 7 experiments (current basis) |
| [`../results/README.en.md`](../results/README.en.md) | Results table + capture method and precision + conclusions + limitations (single source of results) |
| [`../firmware/README.en.md`](../firmware/README.en.md) | Storage rules for firmware and source, flashing commands |
| [`HARDWARE-PROBE.en.md`](HARDWARE-PROBE.en.md) | Hardware facts: measured characteristics of the board, sensor, power supply, and meter |
| [`LOWPOWER-SOURCES.en.md`](LOWPOWER-SOURCES.en.md) | Sources and trade-offs of power-saving methods (official documentation / verified practices) |

Conventions:

- **Documentation goes only in `docs/`**; data only in `results/`; firmware only in `firmware/`; build inputs (YAML / C++) only in `experiments/`.
- Result numbers are maintained only in `results/README.md`, and other documents reference them rather than copying them (to avoid inconsistencies in multiple places).

## Project entry

- [thread-power-lab — Thread Low-Power Experiments](../README.en.md)

## Experiments

- [esphome-d-mtd160-p1s — ESPHome online cell (MTD + native API)](../experiments/esphome-d-mtd160-p1s/README.en.md)
- [esphome-deep-sleep-120s — ESPHome deep sleep at 160 MHz](../experiments/esphome-deep-sleep-120s/README.en.md)
- [esphome-deep-sleep-80mhz — ESPHome deep sleep at 80 MHz](../experiments/esphome-deep-sleep-80mhz/README.en.md)
- [esphome-f-mtd80-p1s](../experiments/esphome-f-mtd80-p1s/README.md)
- [esphome-g-mtd80-p1s-quiet](../experiments/esphome-g-mtd80-p1s-quiet/README.md)
- [esphome-lightsleep-noiot — Control: evidence that light sleep is ineffective (OpenThread component removed)](../experiments/esphome-lightsleep-noiot/README.en.md)
- [esphome-mtd-nodapi-120s — Control: still does not sleep after removing API/mDNS/logging](../experiments/esphome-mtd-nodapi-120s/README.en.md)
- [esphome-pure-sleep — Pure-sleep control (no further wake-ups after waking)](../experiments/esphome-pure-sleep/README.en.md)
- [matter-common — Matter overlay (Thread)](../experiments/matter-common/README.en.md)
- [matter-s2-sleep — Matter deep sleep at 160 MHz](../experiments/matter-s2-sleep/README.en.md)

## Tools

- [c5ops — C5 flashing/reset/diagnostics toolkit (via the S3 BOOT/RESET controller)](../tools/c5ops/README.en.md)
- [ha — HA access tools (login flow, no plaintext credentials checked in)](../tools/ha/README.en.md)
- [power-bench — host-side current capture and accounting](../tools/power-bench/README.en.md)

## Third-party documentation

- [vendored: IoT Power CC host (MIT)](../tools/power-bench/vendor/iotpower_cc_host/NOTICE.md)
- [IoT Power CC Cumulative Power Consumption Monitoring (custom host-side application)](../tools/power-bench/vendor/iotpower_cc_host/README.en.md)
- [IoT Power CC communication protocol (custom decoding notes)](../tools/power-bench/vendor/iotpower_cc_host/docs/protocol.en.md)
- [One measurement = one session (Session): when it starts, when it ends, where the data is, and how to analyze it](../tools/power-bench/vendor/iotpower_cc_host/docs/session-guide.en.md)
- [User manual: how to use the power consumption monitoring software](../tools/power-bench/vendor/iotpower_cc_host/docs/user-guide.en.md)

## Licensing and attribution

- [Attribution and Third-Party Code](../ATTRIBUTION.en.md)

