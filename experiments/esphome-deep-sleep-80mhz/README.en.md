# esphome-deep-sleep-80mhz — ESPHome deep sleep at 80 MHz

- Configuration: identical to the 160 MHz cell; only `pm_config` and `CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ` were changed to 80 MHz
- Firmware: `deliverables/2026-12-17-lowpower/firmware/esphome-ds-80/`
- Measured: **avg 1.049 mA**, floor 0.157 mA, peak 108.7 mA, ≈35 µAh per 120 s (better than 160 MHz)
