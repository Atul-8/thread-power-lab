# esphome-deep-sleep-80mhz — ESPHome 深睡 80 MHz

- 形态：与 160 MHz 格完全相同，只把 `pm_config` 与 `CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ` 改成 80 MHz
- 固件：`deliverables/2026-12-17-lowpower/firmware/esphome-ds-80/`
- 实测：**avg 1.049 mA**，地板 0.157 mA，峰值 108.7 mA，每 120 s ≈35 µAh（优于 160 MHz）
