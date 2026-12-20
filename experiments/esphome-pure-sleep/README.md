# esphome-pure-sleep — 纯睡眠对照（唤醒后不再唤醒）

- 形态：深睡格基础上 `run_duration 3s / sleep_duration 3600s`，1800 s 窗口内不再唤醒
- 固件：`deliverables/2026-12-17-lowpower/firmware/pure-sleep/`
- 实测：**avg 0.155 mA**，地板 0.155 mA，峰值 0.6 mA，每 120 s ≈5 µAh
- 用途：证明仪表的睡眠地板，也是判断其它格「是否真睡」的基准。
