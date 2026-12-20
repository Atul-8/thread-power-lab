# esphome-d-mtd160-p1s — ESPHome online cell (MTD + native API)

- Configuration: MTD, `ot_poll: 120s`, all six PM switches enabled (light sleep enabled), CPU at 160 MHz, log level INFO
- Firmware: `deliverables/2026-12-17-lowpower/firmware/esphome-online/`
- Measured (60 s + 1800 s, 15×120 s segments): **avg 3.905 mA**, floor 2.860 mA, peak 157.6 mA, ≈130 µAh per 120 s
- Conclusion: ESPHome's light sleep cannot truly sleep while the API stays connected,
  so this cell represents the cost of "readable at any time," not a low-power configuration.
