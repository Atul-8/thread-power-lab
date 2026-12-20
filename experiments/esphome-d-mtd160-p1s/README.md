# esphome-d-mtd160-p1s — ESPHome 在线格（MTD + native API）

- 形态：MTD，`ot_poll: 120s`，PM 六开关全开（light sleep 使能），CPU 160 MHz，日志 INFO
- 固件：`deliverables/2026-12-17-lowpower/firmware/esphome-online/`
- 实测（60 s + 1800 s，15×120 s 分段）：**avg 3.905 mA**，地板 2.860 mA，峰值 157.6 mA，每 120 s ≈130 µAh
- 结论：ESPHome 的 light sleep 在 API 常连时无法真正入睡，
  这一格代表「可随时读取」的代价，不是低功耗形态。
