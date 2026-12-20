# matter-common — Matter 覆盖层（Thread）

三个应用覆盖层，编译时由 `tools/build/build_matter.sh --overlay <dir>` 替换进 esp-matter 的 sensors 例程：

| 目录 | 形态 | 固件 |
|---|---|---|
| `app-s2/` | Matter 在线（已配网、订阅活跃），`otLinkSetPollPeriod(120000)` | `deliverables/2026-12-17-lowpower/firmware/matter-online/` |
| `app-s2-ds/` | Matter 深睡，7 s 醒 + 113 s 睡，160 MHz | `deliverables/2026-12-17-lowpower/firmware/matter-ds-160/` |
| `app-s3-ds/` | 同上，80 MHz | `deliverables/2026-12-17-lowpower/firmware/matter-ds-80/` |

实测（15×120 s 分段 ≈1800 s）：

| 形态 | avg | 地板 | 每 120 s |
|---|---|---|---|
| 在线 | 23.767 mA | 24.035 mA | 792 µAh |
| 深睡 160 MHz | **2.160 mA** | 0.157 mA | 72 µAh |
| 深睡 80 MHz | **1.932 mA** | 0.155 mA | 64 µAh |

关键实现点：

1. **未配网时保持 rx-on**（`FabricCount()==0` → rx-on + poll 1 s），否则 PASE 来不及、commissioning 必然失败；
2. 配网后才切 sleepy（poll 120 s），并在上报完成后 `esp_deep_sleep_start()`（固定 7 s 窗，
   实测 `ReportData` 在 7.61 s 完成；6 s 会丢上报）；
3. 深睡期间 HA 显示离线（订阅不跨重启），这是芯片深睡的固有权衡；要「睡着也可达」需 ICD（未启用）。

构建：`bash tools/build/build_matter_s2ds.sh`（或 s3ds），镜像在 `experiments/matter-s{2,3}-sleep/build61ds/`。
