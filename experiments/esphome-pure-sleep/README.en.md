# esphome-pure-sleep — Pure-sleep control (no further wake-ups after waking)

- Configuration: based on the deep-sleep cell, with `run_duration 3s / sleep_duration 3600s`; no further wake-ups within the 1800 s window
- Firmware: `deliverables/2026-12-17-lowpower/firmware/pure-sleep/`
- Measured: **avg 0.155 mA**, floor 0.155 mA, peak 0.6 mA, ≈5 µAh per 120 s
- Purpose: to establish the meter's sleep floor and serve as the baseline for judging whether the other cells "really sleep."
