# thread-power-lab — Thread 低功耗实验

[**English**](README.md) | **简体中文**

> 同一块 **XIAO ESP32-C5 + Grove BME680**，在 **纯 Thread（无 Wi-Fi / 无 BLE）** 网络上，
> 对比两种应用层 **ESPHome（native API over Thread）** 与 **Matter（Matter over Thread）**
> 的功耗形态，并给出可交叉验证的固件、源码与原始数据。

相关参考项目：[zigbee-vs-wifi-lowpower-test](https://github.com/Atul-8/zigbee-vs-wifi-lowpower-test) —— Seeed XIAO ESP32-C5 + Grove BME680 上的受控 Zigbee vs WiFi（ESPHome）功耗基准，6 个变体，每个 600 s。

## 结论（2026-12-17 定稿）

| 实验 | 形态 | 高峰电流 | 低谷电流 (p10) | 活跃期均值 | 睡眠期均值 | 单周期均值 | 每 120 s 电荷 |
|---|---|---|---|---|---|---|---|
| `pure-sleep` | 纯睡眠（不唤醒） | 0.6 mA | 0.154 mA | — | 0.155 mA | **0.155 mA** | **5.2 µAh** |
| `esphome-ds-80` | ESPHome 深睡 6+114 s / 80 MHz | 108.7 mA | 0.156 mA | 39.46 mA | 0.254 mA | **1.049 mA** | **35.0 µAh** |
| `esphome-ds-160` | ESPHome 深睡 6+114 s / 160 MHz | 111.2 mA | 0.156 mA | 45.62 mA | 0.258 mA | **1.274 mA** | **42.5 µAh** |
| `matter-ds-80` | Matter 深睡 7+113 s / 80 MHz | 337.1 mA | 0.154 mA | 28.74 mA | 0.160 mA | **1.932 mA** | **64.4 µAh** |
| `matter-ds-160` | Matter 深睡 7+113 s / 160 MHz | 311.5 mA | 0.156 mA | 32.26 mA | 0.162 mA | **2.160 mA** | **72.0 µAh** |
| `esphome-online` | ESPHome 在线（light sleep + API） | 157.6 mA | 2.505 mA | 46.15 mA | 2.895 mA | **3.905 mA** | **130.2 µAh** |
| `matter-online` | Matter 在线（已配网、订阅活跃） | 136.8 mA | 21.792 mA | 23.77 mA | —（无睡眠期） | **23.767 mA** | **792.2 µAh** |

指标定义：高峰 = 整窗 `i_max` 最大；低谷 = 10 Hz 桶均值 p10；活跃期 = 桶均值 ≥ 10 mA 的加权平均；
睡眠期 = 桶均值 < 10 mA 的加权平均；单周期均值 = 整窗平均电流；每 120 s 电荷 = 单周期均值 × 120 s。

1. **只有芯片深睡才叫低功耗**：深睡格单周期 1.05–2.16 mA、每 120 s 35–72 µAh，睡眠期均值 0.155–0.162 mA，
   与纯睡眠格（0.155 mA / 5.2 µAh）同一地板；不睡的两格是 3.9 mA 与 23.8 mA；
2. **80 MHz 比 160 MHz 省 15–25 %**（ESPHome 42.5→35.0 µAh、Matter 72.0→64.4 µAh）；
3. **Matter 每次唤醒比 ESPHome 贵约 1.7 倍**（64.4 vs 35.0 µAh），
   差在整机启动 + Thread re-attach + CASE 多轮往返；
4. **峰值不代表功耗**：Matter 峰值 311–337 mA 高于 ESPHome 109–111 mA，但每周期电荷只差 1.7 倍。

完整方法与数据：[`results/README.md`](results/README.md)｜实验定义：[`docs/EXPERIMENTS.md`](docs/EXPERIMENTS.md)｜固件：[`firmware/`](firmware/README.md)。

> **仅供参考**：这是受控对比实验（同一块板 / 同一网络 / 同一仪表 / 同 1800 s 窗口），不是产品级功耗上限。
> 实际项目还能继续压低：① 拉长睡眠周期（温湿度不需要 120 s 一次，5–15 min 可把唤醒能量摊薄数倍）；
> ② 优化硬件与电池端供电（LDO 静态、上拉、指示灯等外围损耗都在深睡地板里）；③ 用带 buck-boost 的 PMIC
> 充分利用电池放电区间（常见多榨出 10–25 % 容量）。详见 [`results/README.md`](results/README.md) §5。


## 硬件与拓扑

```
C5（DUT）──802.15.4/Thread──> HAOS 主机（OpenThread Border Router）──IPv6──> HA 集成
   │
   └── IoT Power CC 电流表（USB-C 直通：Type-C 供电即测量，10 kHz 原始 → 10 Hz 归档）
```

**采集路径（重要）**：电流是**从板子自己的 USB Type-C 口直接串入**测量的——上位机 USB-C → IoT Power CC（USB-C 直通式电流表）→ XIAO ESP32-C5 的 Type-C 口。板子由这个口供电并被测量，**不经排针 / 杜邦线 / 外部稳压模块**，避免引线电阻与额外负载带来的误差。


| 角色 | 说明 |
| --- | --- |
| XIAO ESP32-C5（rev v1.0） | 被测设备，802.15.4 |
| HAOS | Core 2026.12.x，OTBR 插件，网络 `<thread-network>`，channel 15 |
| IoT Power CC | 10 kHz 原始 → 10 Hz 均值 → 带时间戳 CSV |

## 7 个实验（全部已测）

| # | 实验 | 形态 |
|---|---|---|
| 1 | `esphome-online` | ESPHome light sleep + API 在线（MTD，poll 120 s） |
| 2 | `matter-online` | Matter 已配网、订阅活跃 |
| 3 | `esphome-ds-160` | ESPHome 深睡 6 s 醒 + 114 s 睡，160 MHz |
| 4 | `esphome-ds-80` | ESPHome 深睡 6 s 醒 + 114 s 睡，80 MHz |
| 5 | `matter-ds-160` | Matter 深睡 7 s 醒 + 113 s 睡，160 MHz |
| 6 | `matter-ds-80` | Matter 深睡 7 s 醒 + 113 s 睡，80 MHz |
| 7 | `pure-sleep` | 唤醒后不再唤醒（纯睡眠地板） |

## 目录（统一管理）

```
docs/          唯一文档根：EXPERIMENTS（实验定义/构建/变量控制）、HARDWARE-PROBE、
               LOWPOWER-SOURCES，索引见 docs/README.md
results/       唯一数据根：README（结果表/方法/结论/限制）、manifest.json、metrics.json、
               csv/<实验>.csv（10 Hz 功耗表）、state/<实验>.json（分段状态）
firmware/      唯一固件根：7 套固件源码与 bootloader/分区表/flash_args（应用镜像 app.bin / sensors.bin 未入库，需用自有 Thread 数据集重编），清单见 firmware/index.json
experiments/   唯一构建输入：ESPHome YAML（4 格 + 2 对照）、Matter C++ 覆盖层（3 套）
tools/         bench（采集守护/导出/汇总）、capture（门禁）、analysis、build、ha、c5ops、s3-reset、power-bench
```

## 复现

1. 编译：全部在 WSL `Ubuntu_26.04__CompileWork`（ESP-IDF v6.1.1 / ESPHome 2026.11.3）；
2. 烧录/采集：见交付包 README 的 `flash_args` 与命令；
3. 数据：`csv/<实验>.csv`（10 Hz，date/clock/t_s/v_avg/i_avg/p_avg）。

## 已知限制

- 归档 10 Hz（100 Hz 路径在当前仪表上不稳定）；
- 交付包采用 15×120 s 连续分段拼接（仪表当天掉线 5 次，分段+重试保证不丢整段）；
- Matter 深睡期间对 HA 呈现离线（订阅不跨重启），这是芯片深睡的固有权衡；解决需 ICD（未启用）。

## 致谢与第三方代码

本项目参考并集成了多个第三方项目与公开资料，完整来源、路径和许可证清单见 [ATTRIBUTION.md](ATTRIBUTION.md)。

- [ESPHome](https://github.com/esphome/esphome/tree/2026.11.3)：BME680 组件与构建工具；其中 ESPHome BME680 的 C++ 驱动为 **GPL-3.0**。
- [ESP-IDF](https://github.com/espressif/esp-idf)、[OpenThread](https://github.com/openthread/openthread)、[esp-matter](https://github.com/espressif/esp-matter)、[Matter SDK/connectedhomeip](https://github.com/project-chip/connectedhomeip)：构建环境、Thread 协议栈与 Matter 覆盖层基础。
- [IoT Power CC host](tools/power-bench/vendor/iotpower_cc_host/README.md)：随仓库内置的 MIT 上位机，用于电流采集与协议解码。
- [zigbee-vs-wifi-lowpower-test](https://github.com/Atul-8/zigbee-vs-wifi-lowpower-test)：同一 Seeed XIAO ESP32-C5 + Grove BME680 平台上的 Zigbee vs WiFi 受控基准。
- [Bosch BME680](https://www.bosch-sensortec.com/products/environmental-sensors/gas-sensors/bme680/)：传感器与数据手册参考；本项目使用 ESPHome 的驱动实现，未内置 Bosch 的 BME68x SensorAPI。

## 许可证

本项目自有代码采用 MIT License，详见 [LICENSE](LICENSE)。第三方组件保留其各自许可证，其中包括以 GPL-3.0 发布的 ESPHome BME680 C++ 驱动；完整清单见 [ATTRIBUTION.md](ATTRIBUTION.md)。随附的 IoT Power CC 上位机许可信息见 [NOTICE](tools/power-bench/vendor/iotpower_cc_host/NOTICE.md)。
