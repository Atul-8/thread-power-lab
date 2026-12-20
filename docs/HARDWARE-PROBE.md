# HARDWARE-PROBE — 在线硬件只读识别记录

> 目的：回答"板上到底是什么芯片"，避免烧错目标（红线：板型未知不许烧固件）。
> 方法：`esptool` 只读识别（`flash-id`），未写、未擦、未烧。
> 执行：2026-12-10，Windows 宿主。

## 1. 当前在线设备

命令：`Get-CimInstance Win32_PnPEntity | ? Name -match "\(COM\d+\)"`

| 名称 | DeviceID |
| --- | --- |
| USB 串行设备 (COM56) | `USB\VID_303A&PID_1001&MI_00\<instance>` |
| USB 串行设备 (COM74) | `USB\VID_303A&PID_1001&MI_00\<instance>` |
| 蓝牙链接上的标准串行 (COM10/COM11) | 蓝牙虚拟串口，非本实验设备 |

MG24 检查：`Get-PnpDevice -PresentOnly | ? InstanceId -match "VID_2886"` → **无结果**（MG24 当前未接入）。

## 2. COM74 识别

```text
$ python -m esptool --port COM74 --before default-reset --after watchdog-reset flash-id
Detecting chip type... ESP32-S3
Chip type:          ESP32-S3 (QFN56) (revision v0.2)
Features:           Wi-Fi, BT 5 (LE), Dual Core + LP Core, 240MHz, Embedded PSRAM 8MB (AP_3v3)
Crystal frequency:  40MHz
MAC:                <mac>
Detected flash size: 8MB
exit=0
```

结论：COM74 = **ESP32-S3**，无 802.15.4 → 不是本实验的 C5/C6，不参与。

## 3. COM56 识别

```text
$ python -m esptool --port COM56 --before default-reset --after watchdog-reset flash-id
Detecting chip type... ESP32-C5
Chip type:          ESP32-C5HR8 (revision v1.0)
Features:           Wi-Fi 6 (dual-band), BT 5 (LE), IEEE802.15.4, Single Core + LP Core, 240MHz,
                    No Embedded Flash, Embedded PSRAM 8MB (AP_3v3)
Crystal frequency:  48MHz
MAC:                <mac>
BASE MAC:           <mac>
MAC_EXT:            <mac-ext>
Detected flash size: 8MB
exit=0
```

结论：COM56 = **ESP32-C5HR8 (rev v1.0)**，具备 IEEE 802.15.4（Thread 射频硬件在位），8 MB flash。
与 `README.md` / `experiment.yaml` 记录的"DUT = XIAO ESP32-C5，COM56"一致。

## 4. 首次尝试的失败记录（如实保留）

`--before no-reset` 的第一次探测失败：

```text
$ python -m esptool --port COM74 --before no-reset flash_id
ERROR: A fatal error occurred: Failed to connect to Espressif device: Invalid head of packet (0x49):
       Possible serial noise or corruption.
```

原因：板子当前在跑应用、未处于 bootloader/下载模式，`no-reset` 无法同步。改用
`--before default-reset --after watchdog-reset`（复位优先 watchdog）后成功。两次均只读。

## 5. 对方案的影响（待用户确认）

- §5 第 6 条"Matter 板型确认"：C5 已由芯片层确认（C5HR8），非推断。
- §5.9 决策树所需"C6 是否在手"：**当前在线设备中没有 C6**（仅 C5 + S3）。C6 若存在但未接入，需用户确认。
- 烧录前置条件：`config.snapshot` 数量 = **0**（`Get-ChildItem -Filter config.snapshot` 计数），
  按红线"不许无 config 快照烧录"，当前不具备烧录条件。
- 编译产物：`firmware-thread/build/` 不存在（`Test-Path` = False），**没有可烧的 .bin**。

## 6. P0-A 验收探测注意：HAOS 侧 Thread 接口是 wpan0，不是 lowpan0

> 记录：2026-12-12 04:25，P0-A 验收观察期间实测。

- 实测命令 `ping6 -I lowpan0 <addr>` 在 HAOS（core 2026.12.1，OTBR addon v3.0.1，
  SSH addon shell / host_network）实测报错：`ping6: bad address 'lowpan0'`。
- 实测 `ip -br link show`：HAOS 侧 Thread 接口名为 **wpan0**（POINTOPOINT, NOARP, UP, LOWER_UP），
  不存在 lowpan0。
- 正确用法：`ping6 -c3 -I wpan0 <addr>`。Thread 链路本地地址探测必须绑 wpan0，
  否则源接口由内核按路由选择，语义不唯一。
- C5 链路本地地址由 EUI-64 U/L 位翻转推导：extaddr `<eui-64>` →
  `<link-local>`（2026-12-12 04:24 实测 100% 丢包，C5 未入网；
  该探针可在 C5 入网后作为独立入网证据复用）。
- 实测结论：HAOS OTBR 环境下 ping6 一律用 `-I wpan0`；`lowpan0` 是通用 Linux 预想名，
  在 HAOS 上必错。

## 7. P0-A 验收附带发现（2026-12-12 05:06）

- **ESPHome openthread 设备在线上用随机 extaddr，不是出厂 EUI-64**：C5 出厂
  `<eui-64>`（esptool 实读），但 OTBR 日志/SRP 里设备身份是
  `<extaddr>` / link-local `<link-local>`（首字节 fa=本地管理位随机）。
  按 EUI-64 推导 link-local 找 C5 在本实验栈上**必然失败**；正确做法是从 OTBR SRP
  注册记录拿 ML-EID / host 地址。真身确认手段：SRP Host 名
  `esphome-s1-no-sleep.default.service.arpa.` + mDNS unique_id `<mac>`。
- **HA 2026.12 config flow 步进已移到 REST**：websocket 只剩
  `config_entries/flow/progress|subscribe`，`config_entries/flow/dialog` 报
  `unknown_command`。程序化采用：`GET/POST /api/config/config_entries/flow/{flow_id}`
  （POST body `{"user_input": {}}` 确认 discovery_confirm）。

## 8. 2026-12-14 换机后的硬件重映射

> **本节是追加记录，§1–§7 是换机前那台机器的实测历史，保留原样**：其中的 `COM74` / `COM23` /
> `COM4` 只代表当时的口，不是现在的口。换机后同一角色的端口都变了（或合并），一律以本节为准。

### 8.1 当前实测映射（唯一事实）

| 角色 | 端口/地址 | 证据 |
| --- | --- | --- |
| HA（树莓派，HAOS 18.4，HA 2026.12.1） | **`http://<ha-host>/`（端口 80，不是 8123）** | Observer `Supervisor: Connected / Health: Healthy`；登录成功；OTBR 3.0.1 `started`、Matter Server 9.0.4 `started` |
| Thread 网络 | `<thread-network>` ch=15 pan=`<pan-id>`，dataset_id `<dataset-id>` | `thread/list_datasets` |
| DUT ESP32-C5 | **COM56**（USB-Serial/JTAG；非下载态打不开，固件控制台关时正常） | `ESP-ROM:esp32c5-eco2-20250121`，MAC `<mac>`，flash 8 MB |
| C5 的 UART0 日志 | **COM76**（CH343；只接了 C5 的 D6 = UART0 TX，**单向收日志**） | 抓到 C5 ROM 打印 |
| S3 复位控制器 | **COM34**（XIAO ESP32-S3，USB 原生口；REPL 走 USB-Serial/JTAG） | `ESP-ROM:esp32s3-20210327`，MAC `<mac>` |
| S3→C5 接线 | S3 **D0 = GPIO1 → C5 BOOT**（低有效）；S3 **D1 = GPIO2 → C5 RESET/EN**（低有效） | 用户确认 + Seeed 官方 pinout；实测 `dl` / `reset` 可把 C5 打进/打出下载模式 |

调试变体（`embedded/firmware-thread/sdkconfig.defaults.debug`）的控制台是 **UART0 主控制台**
（`CONFIG_ESP_CONSOLE_UART_DEFAULT=y` + `CONFIG_ESP_CONSOLE_SECONDARY_NONE=y`）：应用日志走
**COM76**（C5 D6 = UART0 TX），**不再走 COM56**（USB-Serial/JTAG）。此前 `.debug` 用 USB 控制台，
COM76 只能看到 ROM 行。

### 8.2 旧值 → 新值（按语义换，不是一律替换）

| 旧记录 | 现在 | 说明 |
| --- | --- | --- |
| `COM74` | **COM34** | S3 复位控制器（ESP32-S3，USB 原生口） |
| `COM21` / `COM22` | **COM34** | 旧记录里 S3 曾有两个口/命令口，现在合并成一个 |
| `COM23` | **COM76** | 旧 DAPLink 抓 C5 UART0 日志 → 现 CH343，单向收日志 |
| `COM4` | **COM56** | 更早机器的 C5 USB 口；C5 现在就是 COM56（不变） |
| `COM75` | **HA 侧 `/dev/ttyACM0`，460800** | 是 **MG24 RCP** 串口，不是 S3！MG24 现在插在 HA 主机上 |
| `COM10` / `COM11` | 不变 | 蓝牙虚拟串口，与实验无关 |

**已废弃**：`COM74` / `COM75` / `COM21` / `COM22` / `COM23` 在本机不再存在（COM75 的物理设备
已挪到 HA 主机，见 `01_mg24_rcp/`、`02_ha_otbr/` 里的旧记录，那些历史原样保留）。

### 8.3 S3 控制器（COM34）命令集与启动横幅

固件源码在 `tools/s3-reset/`，新固件跑 USB-Serial/JTAG REPL（`CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y`），
启动横幅：

```text
OK s3-reset ready p1=GPIO1(D0) p2=GPIO2(D1)
```

实测可用命令：

```text
ping                 # -> pong + 当前映射
map <p1> <p2>        # 建立/重设 GPIO 映射
hold <1|2>           # 拉低对应脚
rel <1|2>            # 释放对应脚
reset                # RESET 脉冲 150 ms
boot                 # 拉低 BOOT + 脉冲 RESET；BOOT 保持低，等 esptool 连上后再 rel 1
dl [ms]              # 一条命令进下载模式并自动释放（默认 1500 ms）
```

一键进下载模式的推荐用法：`python tools/c5ops/flash.py --s3-cmd "dl 1500"`；需要 BOOT 一直压低
等 esptool 握手时用 `--s3-cmd boot`，烧完 `--s3-cmd "rel 1"`。

### 8.4 端口口径的落地位置

- 工具默认值：`tools/s3-reset/*.py` = COM34（S3）/ COM76（日志）或 COM56（C5），`tools/c5ops/flash.py`
  = COM56 + COM34（`C5_PORT` / `C5_S3_PORT` 可覆盖），`tools/experiments/run_matrix.py` =
  COM34 / COM56 / COM76（`--s3-port` / `--port` / `--console-port`）。
- `tools/s3-reset/monitor_com4.py` 名字保留（历史 grep 用），内部默认已改成日志口 COM76。
