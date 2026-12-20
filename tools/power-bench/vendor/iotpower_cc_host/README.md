# IoT Power CC 累计功耗监测（自研上位机）

合宙（AirM2M / openLuat）**IoT Power CC** 功耗表的替代上位机，专注一件事：
**长时间（几小时～几天）连续测量电流、电压、功率，并累计电量（mWh / Wh）**。

官方客户端与 `iot_parser.dll` 随 `gitee.com/openLuat/iot-power` 仓库暂停而无法下载，
本项目直接与设备 USB 通信（WinUSB bulk），协议已在真机上逐字段验证（见 [`docs/protocol.md`](docs/protocol.md)）。

## 快速开始

```bat
:: 1) 设备 PC 口用数据线接电脑（不是输出口），屏幕亮起
:: 2) 双击 run.bat
```

窗口里最重要的数字是 **累计电量（Wh）**，下面是 mWh / J；右侧是运行时长、平均功率、中断次数。
下方是实时电压/电流波形（最近 10 s，保留 min/max 包络，短脉冲不会丢）。

数据自动落盘（一次测量 = 一个会话目录，详见 [`docs/session-guide.md`](docs/session-guide.md)）：

| 文件 | 内容 |
| --- | --- |
| `out/sessions/<run_id>/samples-YYYYMMDD.csv` | **每秒一行**：时间、电压/电流/功率均值与极值、本秒电量、累计电量、样本数 |
| `out/sessions/<run_id>/checkpoint.json` | 累计电量断点（每 10 s 原子写），重启后**接着累计** |
| `out/sessions/<run_id>/meta.json` | 开始/结束时间、结束原因、设备与固件版本、标定、汇总 |
| `out/sessions/<run_id>/report.md` | `--report` 生成的分析报告（另有 `report-per-minute.csv`） |

体量：**约 12.2 MB/天**（86400 行 × 148 B）；10 kHz 原始采样不落盘（那样 2.7 GB/天），
需要看细节时用 `--record` 单独抓一段。

## 文档

- [`docs/user-guide.md`](docs/user-guide.md)：**用户手册**（接线、三种用法、仪表盘/历史/分析/对比、FAQ、精度边界）
- [`docs/design/ui-spec.md`](docs/design/ui-spec.md) + [`docs/design/mockup.html`](docs/design/mockup.html)：UI 规格与**可交互原型**（单文件离线，浏览器直接打开）
- [`docs/session-guide.md`](docs/session-guide.md)：一次测量=一个会话（开始/结束触发、存储布局、分析）
- [`docs/protocol.md`](docs/protocol.md)：采样帧/标定帧/握手帧的逐字段说明与换算
- [`docs/api.md`](docs/api.md)：**固件 1.3.0 支持的全部命令字**（实测/文档/危险分级）、官方 `iot_parser.dll` 接口对照、本仓库上位机的 Python/CLI/推流接口
- [`docs/official-artifacts.md`](docs/official-artifacts.md)：官方开源/发布物清单——发布包内附的 `.iotpl3` 格式文档、`iot_recoder` CLI 参数、内嵌 DLL 的 **63 个导出符号**、客户端翻译文件里的功能面，以及提取/复现方法

## 一份数据，多路消费（录制不被观看阻塞）

USB 是独占设备，所以**只允许一个采集端**；但数据通过内部总线（`src/interface/hub.py`）
分发给任意多个消费者，每个消费者有**自己的有界队列**：

```
                       ┌── 秒级日志（journal，必须完整）
设备 → 采集线程 → DataHub ─┼── GUI 波形（可随时开关）
   (唯一持有 USB)          ├── CSV 录制（可随时开关）
                       └── StreamServer :8766 ──┬── GUI「观看模式」（另一个进程）
                                                ├── CLI --watch（任意多个）
                                                └── 你自己的脚本（NDJSON）
```

- 发布用 `put_nowait`：**生产者永不阻塞**；某个消费者卡住时只丢它自己的消息，并单独计数
- 状态栏/`--watch` 会显示 `总线 发布N 丢弃M` 和每路订阅者的队列深度，掉帧不会被隐藏
- 跨进程观看走本地回环 NDJSON（默认 `127.0.0.1:8766`），只读、不碰设备

```bat
:: 终端 A：采集 + 录制 + 推流（唯一占设备）
python -m src.presentation.cli --monitor --seconds 0

:: 终端 B：图形界面自动进入「观看模式」（不抢设备，可开多个）
run.bat

:: 终端 C：命令行观看（纯文本，可挂多个）
python -m src.presentation.cli --watch
```

## 累计是怎么算的

```
P(t) = V(t) × I(t)                       # 每个采样点（10 kHz）
E   += Σ P(t) × 1/10000                  # 焦耳（W·s），内部全精度累加
显示  Wh  = E / 3600 ,  mWh = E / 3.6
```

- 标定系数每次连接都从设备读取（每台不同，绝不能硬编码）
- 断点保存后重启：累计值、样本数、中断次数、极值全部恢复，只在日志里继续追加
- 掉线/拔插：看门狗每 1 s 检查，自动重连（2 s 起指数退避到 30 s），**累计不清零**，中断次数 +1
- 崩溃安全性：日志每行 `flush()`，断点原子替换（临时文件 + fsync + rename）→ 最多丢当前 1 秒
- **数据流停滞检测**：连续 5 s 收不到采样帧（USB 挂起 / 设备复位 / 电脑睡眠）判定为中断，自动重连，中断次数 +1
- **单实例锁**：同一断点文件只允许一个进程写（`session.json.lock` 记 PID），防止两个实例互相覆盖累计值

## 命令行（适合挂机跑几天，无界面）

```bat
:: 一直跑，Ctrl+C 停止（会保存断点）
python -m src.presentation.cli --monitor --seconds 0

:: 跑 8 小时
python -m src.presentation.cli --monitor --seconds 28800

:: 换会话目录 / 命名 / 不清零直接开新会话
python -m src.presentation.cli --monitor --session-dir D:\sessions --name 待机电流
python -m src.presentation.cli --monitor --reset

:: 自动开始/结束：电流 ≥50mA 持续 3s 开始；<5mA 持续 10s 结束
python -m src.presentation.cli --monitor --auto-start-ma 50 --auto-stop-ma 5

:: 看历史会话 + 出报告（含续航估算）
python -m src.presentation.cli --sessions
python -m src.presentation.cli --report latest --battery-mah 2000

:: 设备列表 / 快速自检 / 抓一段全分辨率 CSV
python -m src.presentation.cli --list
python -m src.presentation.cli --probe --seconds 10
python -m src.presentation.cli --record out\raw.csv --seconds 30 --decimate 1
```

## 实测（本机 CC-7A5DC6A10，充电负载）

| 项 | 数值 |
| --- | --- |
| 电压 / 电流 / 功率 | 4.92 V / 360 mA / 1.77 W |
| 采样率 | ~9974–10002 Hz，丢包 0 |
| 12 s 累计 | 5.97 mWh（理论 1.778 W × 12 s = 5.93 mWh） |
| 60 s 连续采集 | 752 帧 / 601600 样本 / 10002 Hz / 丢包 0 |

## 已知限制（如实标注）

- **绝对精度未标定**：只验证了「采样率、帧完整性、能量积分自洽」；要 ±0.5% 级结论请用已知负载
  （如 0.1% 精密电阻 + 稳压源）对比，把设备屏幕读数与日志值一起记录。
- 只覆盖 **IoT Power CC**；Pro / Plus / 经典版帧格式未实测。
- 掉线重连逻辑已实现但**未用真实拔插验证**（怕把接口留在独占态）；建议第一次长时间挂机时留意"中断次数"。
- 输出电压/电流设置（PPS）未实现 —— CC 是纯测量版。

## 故障排查

- **`设备被其它程序独占（WinUSB Access denied）`**：WinUSB 接口独占。先关掉官方客户端 / 任何
  `iot-power-cc-monitor.exe`（本机曾残留 9 个），再 `python tools\reset_device.py`，仍不行就拔插一次。
- **不要用任务管理器强杀正在采集的进程**：会把接口留在独占态，只能拔插恢复（本项目 GUI 正常关窗会优雅释放）。

## 工程结构（七层分治）

```
src/shared/         常量与单位换算（零第三方依赖）
src/core/           frames 帧解析 · calibration 标定换算 · session 采集线程
                    energy 电量积分与断点 · aggregate 秒级聚合 · journal 按天日志 · recording CSV
src/interface/      usb_transport（WinUSB/独占诊断/端点自恢复）· monitor（长时间看门狗）· service（单次会话门面）
src/presentation/   gui/monitor_app（主界面）· cli（--monitor 守护模式）
testing/            pytest：协议/换算/采集/能量/聚合/日志，共 32 例（真机抓包回放，无硬件可跑）
docs/protocol.md    逆向协议说明（帧格式、标定、换算、社区资料差异）
tools/              抓包存 fixture、设备恢复、UI 截图冒烟
```

依赖方向：`presentation → interface → core → shared`。

## 测试

```bat
python -m pytest testing -q        :: 32 例，不需要设备
```

## 致谢与第三方代码

协议解码参考了下列公开资料，**未复制其源码**（只借鉴协议事实，并在真机独立复现）：

- [chenxuuu/IoT-Power-Tools](https://github.com/chenxuuu/IoT-Power-Tools)（GPL-3.0）：屏幕 `0xF0` 资源监控帧格式
- [openLuat/iot-power](https://gitee.com/openLuat/iot-power)（官方，已暂停；经 [fork](https://gitee.com/NOP404_admin/iot-power) 读取）：动态库 API 语义
- [y5000/IoT-Power-CC-SDK](https://github.com/y5000/IoT-Power-CC-SDK)、[lurenjiamax/iotpower-cc-lib](https://github.com/lurenjiamax/iotpower-cc-lib)：帧布局与命令类型的二手描述

## 许可证

MIT。依赖：`pyusb`(BSD)、`libusb-package`(BSD)、`numpy`(BSD)；Tkinter 为 Python 自带。
