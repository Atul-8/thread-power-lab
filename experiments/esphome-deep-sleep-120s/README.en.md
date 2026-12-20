# esphome-deep-sleep-120s — ESPHome deep sleep at 160 MHz

- Configuration: MTD, `deep_sleep: run_duration 6s / sleep_duration 114s` (120 s period), CPU at 160 MHz,
  `ot_poll: 120s`, `output_power: 0 dBm`, Thread only (no BT/WiFi)
- Firmware: `deliverables/2026-12-17-lowpower/firmware/esphome-ds-160/`
- Measured (15×120 s segments ≈1800 s): **avg 1.274 mA**, floor 0.157 mA, peak 111.2 mA, ≈42 µAh per 120 s
- Wake window compression verified: 4 s loses API reports; reverted to 6 s.
