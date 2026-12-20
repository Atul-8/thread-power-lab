# esphome-deep-sleep-120s — ESPHome 深睡 160 MHz

- 形态：MTD，`deep_sleep: run_duration 6s / sleep_duration 114s`（120 s 周期），CPU 160 MHz，
  `ot_poll: 120s`，`output_power: 0 dBm`，纯 Thread（无 BT/WiFi）
- 固件：`deliverables/2026-12-17-lowpower/firmware/esphome-ds-160/`
- 实测（15×120 s 分段 ≈1800 s）：**avg 1.274 mA**，地板 0.157 mA，峰值 111.2 mA，每 120 s ≈42 µAh
- 唤醒窗经过压缩验证：4 s 会丢 API 上报，回退到 6 s。
