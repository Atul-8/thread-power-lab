# 低功耗四格：上游依据与判定

> 范围：`esphome-s2-sleep` / `esphome-s3-static-ip-sleep` / `matter-s2-sleep` / `matter-s3-static-ip-sleep`。
> 传感器硬约束（BME680 @0x76、GPIO9/10、100 kHz、8X/4X/4X、IIR 3X、320 °C/150 ms、120 s）本次未改动，见
> [DECISIONS.md](DECISIONS.md) D1 与 `tools/check/check_sensor_parity.py`。

## 0. 对 `DECISIONS.md` D3「依据」的更正（重要）

D3 原文写「本仓库的 esp-matter v1.6.1 树（含 connectedhomeip）**没有** ICD/SLEEPY 支持（Kconfig 与源码均无相关符号）」——**该说法不成立**，本机实测：

| 证据 | 位置（本机路径） |
| --- | --- |
| `menuconfig ENABLE_ICD_SERVER`，`depends on OPENTHREAD_MTD`，默认 n | `esp-matter/connectedhomeip/connectedhomeip/config/esp32/components/chip/Kconfig:414` |
| ICD 参数项 `ICD_FAST_POLL_INTERVAL_MS` / `ICD_SLOW_POLL_INTERVAL_MS` / `ICD_IDLE_MODE_INTERVAL_SEC` / `ICD_ACTIVE_MODE_INTERVAL_MS` / `ICD_ACTIVE_MODE_THRESHOLD_MS` / `ENABLE_ICD_LIT` | 同上 417–470 |
| ICD 管理实现 `src/app/icd/server/ICDManager.cpp` 等 | `connectedhomeip/src/app/icd/server/` |
| esp-matter 自己的 ICD 应用示例 | `esp-matter/examples/icd_app`（`sdkconfig.defaults` 里 `CONFIG_OPENTHREAD_MTD=y` + `CONFIG_ENABLE_ICD_SERVER=y`） |
| esp-matter 封装 `esp_matter_icd_configuration.cpp`（`s_enable_icd_server = CHIP_CONFIG_ENABLE_ICD_SERVER`） | `esp-matter/components/esp_matter/` |

### 0.1 本板卡（ESP32-C5）的关键限制：上游 ICD 示例不支持 C5

`esp-matter/examples/icd_app/README.md:3` 原文：

> This example creates a Matter ICD device using the ESP Matter data model.
> **Currently it is available for ESP32-H2 and ESP32-C6.**

本机实测与之一致：在 ESP32-C5 上启用 `CONFIG_OPENTHREAD_MTD=y` + `CONFIG_ENABLE_ICD_SERVER=y` 后，
设备能启动并打印 `Setting OpenThread device type to SLEEPY END DEVICE`，但**每 ~1.3 s 自复位**
（`rst:0x3 RTC_SW_HPSYS`，30 s 内 23 次 `OpenThread started`，NVS `reboot-count` 持续增长，
`chipDie`/panic 均为空）；配过网（fabric 存在）也一样。手写 `otThreadSetLinkMode(rx-off)` 的路线
则触发 `Chip stack locking error at data-model-provider/Provider.cpp:68` → `chipDie`。

因此 matter 侧 S2/S3 在本板卡**不可测**，不属于配置调优问题。

结论更正为：**Matter 级 ICD/SED 在本树是上游支持的，只是 `examples/sensors` 没启用**；S2/S3 当前没有启用它是选择，不是能力缺失（见 §4 决策项）。

## 1. 上游依据

### 1.1 ESPHome（esphome 侧）

| 结论 | 依据 |
| --- | --- |
| `device_type: MTD` + `poll_period` 是**官方支持**的休眠路径（schema 只允许 MTD 配 `poll_period`，FTD 配置直接报错） | <https://github.com/esphome/esphome/blob/dev/esphome/components/openthread/__init__.py> |
| 官方动作 `openthread.set_poll_period`（运行期改 poll） | 同上（`automation.register_apply_action("openthread.set_poll_period", ...)`） |
| poll 生效的完整语义：`mRxOnWhenIdle = (poll_period == 0)` → MTD 有 poll 即为 SED；同时 `otLinkSetPollPeriod()`，并把 child timeout 设为 `max(4×poll, 240 s)`、child supervision 按 poll 推导 | <https://github.com/esphome/esphome/blob/dev/esphome/components/openthread/openthread.cpp> |
| 组件文档（ESPHome 2026.11.3，与本机 `esphome version` 一致） | <https://esphome.io/components/openthread/> |
| 组件源码里 TODO：SSED（synchronized sleepy end device）尚不支持 | `__init__.py` / `openthread.cpp` 注释 |

本机核验（`~/esphome-venv/lib/python3.12/site-packages/esphome`，即实际参与编译的 2026.11.3）：
`CONF_POLL_PERIOD` 校验、`set_poll_period`、`openthread.cpp` 中 `link_mode_config.mRxOnWhenIdle = this->poll_period_ == 0;` 均存在。

### 1.2 Matter / esp-matter（matter 侧）

| 结论 | 依据 |
| --- | --- |
| ESP32 上 Matter SED 的上游实现 = `CONFIG_OPENTHREAD_MTD=y` + `CONFIG_ENABLE_ICD_SERVER=y`（+ ICD 参数），由 ICD Manager 接管 poll 节奏 | <https://github.com/project-chip/connectedhomeip/blob/master/config/esp32/components/chip/Kconfig>（`menuconfig ENABLE_ICD_SERVER`，`depends on OPENTHREAD_MTD`） |
| Espressif 官方 ICD 示例（matter SED 的标准做法，含 fast/slow poll 与 active/idle 模式参数） | <https://github.com/espressif/esp-matter/tree/main/examples/icd_app> |
| `examples/sensors`（本实验 6 格的宿主示例）**不带** ICD，默认是 always-on 路由器/中继角色 | 本机 `esp-matter/examples/sensors/sdkconfig.defaults*`（无 ICD 项）；门限 `depends on OPENTHREAD_MTD` 默认 n |

### 1.3 OpenThread API 语义（判 matter 改动是否站得住）

| API | 官方语义 | 依据 |
| --- | --- | --- |
| `otLinkSetPollPeriod(instance, ms)` | “Set/clear **user-specified/external data poll period for sleepy end device**”；**只改 poll 周期，不改 child timeout**（要改须另调 `otThreadSetChildTimeout()`）；最小非零值 `OPENTHREAD_CONFIG_MAC_MINIMUM_POLL_PERIOD`(10 ms)，0 = 清除 | <https://github.com/openthread/openthread/blob/main/include/openthread/link.h> |
| `otThreadSetLinkMode()` | 决定 `mRxOnWhenIdle`；本机 OpenThread 源码：`Mac::UpdateIdleMode()` 里 `shouldSleep = !mRxOnWhenIdle`（rx-on 常开时永不休眠）；`DataPollSender::StartPolling()` 内含 `OT_ASSERT(!Mle::IsRxOnWhenIdle())`；`SetExternalPollPeriod()` 只在 poll 已启动（`mEnabled`）时才重排 | <https://github.com/openthread/openthread/blob/main/include/openthread/thread.h>（本机 `~/.espressif/v6.1/esp-idf/components/openthread/openthread/src/core/` 对照实现） |

推论（本轮修正的直接原因）：**只调 `otLinkSetPollPeriod()` 而 link mode 仍 `RxOnWhenIdle=true` 时，poll 定时器根本不会启动，radio 保持常收 → 没有省电效果**。要让改动“站得住”，必须同时把 link mode 设成 rx-off（除非启用 ICD Manager，由它做）。

## 2. 四格判定与编译结果

| 格子 | 采用做法（具体字段/函数） | 上游依据 | 判定 | 编译结果 |
| --- | --- | --- | --- | --- |
| `esphome-s2-sleep` | `openthread: device_type: MTD` + `poll_period: 10s`（ESPHome 自动做 link mode rx-off + `otLinkSetPollPeriod` + child timeout/supervision 推导） | esphome `openthread/__init__.py`、`openthread.cpp`；<https://esphome.io/components/openthread/> | **upstream-verified** | 见 §3 |
| `esphome-s3-static-ip-sleep` | 同 S2，`poll_period: 60s`（本轮修掉 `project.yaml` 里 `ot_poll: 10s` 覆盖 `base.yaml` 60s 的问题） | 同上；地址稳定性用稳定 EUI-64 + SLAAC（decisions D4），ESPHome 无 Thread 静态地址配置项 | **upstream-verified** | 见 §3 |
| `matter-s2-sleep` | `CONFIG_OPENTHREAD_FTD=n / MTD=y` + `app_main` 内 `otThreadSetLinkMode(rx-off)` → `otLinkSetPollPeriod(1000)` → `otThreadSetChildTimeout(max(4·poll,240))`，三步都在 `ThreadStackMgr().LockThreadStack()` 内 | 每个 API 有官方文档：<https://github.com/openthread/openthread/blob/main/include/openthread/link.h>、<https://github.com/openthread/openthread/blob/main/include/openthread/thread.h>；本机 OpenThread `mac.cpp`/`data_poll_sender.cpp` 证明 rx-off 是前提；与 ESPHome MTD 实现同构 | **custom**（esp-matter `examples/sensors` 无 SED 路径；本格是自定的「MTD + rx-off + poll」组合；**Matter 级 ICD 未启用**，不能称为 “Matter SED”） | 见 §3 |
| `matter-s3-static-ip-sleep` | 同 S2，poll 60000 ms | 同上 | **custom**（同上） | 见 §3 |

判定口径：`upstream-verified` = 官方组件文档/源码直接支持该配置方式；`documented-but-adapted` = 用到的每个 API 有官方文档、但没有官方示例走这条路（组合与时机是本仓库自定）；`custom` = 无官方示例可循、由本仓库自行组合（`matter-s2/s3` 属此类）。

> 注意：`custom` 的理由**不是**「esp-matter 没有 ICD/SED」——§0 已证明它**有**（`CONFIG_ENABLE_ICD_SERVER` + `examples/icd_app`）。理由是：本格刻意只做 Thread 层 SED，不启用 Matter 层 ICD（见 §4 决策项）。


## 3. 本轮改动与编译验证

改动文件：

- `experiments/esphome-s3-static-ip-sleep/project.yaml`：`ot_poll: 10s` → `60s`。
  证据：改动前 `esphome config` 解析出 `poll_period: 10s`（顶层 substitution 覆盖 package 内定义），与 S3 设计（60 s）不一致。
- `experiments/matter-common/app-s2/app_main.cpp`、`app-s3/app_main.cpp`：
  1. 补 `otThreadSetLinkMode()`（`mRxOnWhenIdle=false, mDeviceType=false, mNetworkData=false`）——没有它 poll 不生效（§1.3）；
  2. `otLinkSetPollPeriod(1000 / 60000)` 保留；
  3. 补 `otThreadSetChildTimeout(max(4×poll,240 s))`（`link.h` 明确 poll 不改 child timeout）；
  4. 三个调用都移进 `ThreadStackMgr().LockThreadStack()` 临界区（原实现是在 `UnlockThreadStack()` 之后直接调 OT API，与 OpenThread 任务并发，属线程安全缺陷）；
  5. 传感器与采样配置一字未动。

编译（WSL Ubuntu-24.04，matter 用 IDF 6.1.1 + esp-matter v1.6.1，esphome 用 2026.11.3）：

| 格子 | 命令 | 结果 |
| --- | --- | --- |
| esphome-s2 | `esphome compile project.yaml` | ✅ `INFO Successfully compiled program.` |
| esphome-s3 | 同上（改 60 s 后重编） | ✅ `INFO Successfully compiled program.`，代码生成 `main.cpp:163 set_poll_period(60000)` |
| matter-s2 | `build_matter.sh --job lowpower-s2 --overlay app-s2 --extra-defaults-file sdkconfig.defaults.mtd` | ✅ `MATTER BUILD DONE: job=lowpower-s2 size=1679824 bytes` |
| matter-s3 | 同上 `--job lowpower-s3 --overlay app-s3` | ✅ `MATTER BUILD DONE: job=lowpower-s3 size=1680304 bytes` |

构建源 = `f50bfc2`（HEAD：ESPHome BME680 驱动 + `ScheduleLambda` 修复 + 本 SED 改动）。四格编译全部通过，`tools/check/check_sensor_parity.py` → `PARITY OK`（含 overlay identity：app-s2/app-s3 与 app/ 除 `app_main.cpp` 外逐字节相同）。

### 3.1 备注

- **编译期踩坑（已修）**：IDF 6.1 的 OpenThread 里 `otThreadSetChildTimeout()` 返回 `void`，当 `otError` 接收会 `-Werror` 直接失败；改成不接返回值、用 `otThreadGetChildTimeout()` 回读打日志。
- **注意覆盖**：`.tmp/make_s2_overlay.sh` / `make_s3_overlay.sh` 生成的是「只调 poll」的旧版本，重跑会把本轮的 SED 块抹掉（已发生过一次）。要重跑请先把 SED 块加进脚本。
- **构建互斥**：`build_matter.sh` 以前所有 job 共用 `$SRC_DIR/sdkconfig` 与 `$SRC_DIR/main/*`，两格构建不能交错（曾因删共享 sdkconfig 打断 s1 构建）。现脚本已按 job 独立 `-D SDKCONFIG="$BUILD_DIR/sdkconfig"`；`main/` 覆盖仍需串行，故本轮按「等其它 build_matter.sh 退出再编」执行。

## 4. 仍存疑 / 需要决策

1. **Matter 级 ICD（真 Matter SED）未启用**：上游标准做法是 `CONFIG_ENABLE_ICD_SERVER=y` + `CONFIG_ICD_*`（见 §1.2、`examples/icd_app`）。启用会改变设备与 HA 的交互模型（active/idle 模式、ICD check-in、订阅节奏），必须在 DUT 上验证 HA 实体不断线后才能真正换成这条路。当前选择：先做 Thread 层 SED（可验证、与 ESPHome 侧同构），Matter ICD 作为下一阶段 A/B。
2. **rx-off 对 HA 侧的时延影响未上机验证**：poll=1 s（S2）影响应很小；poll=60 s（S3）时 HA 下行命令最坏延迟 60 s，120 s 上报是设备主动发起、不受影响。需要在 Matter 侧确认配对/订阅流程不会超时。
3. ~~overlay 依赖 `examples/sensors/main/drivers/` 的既有内容~~ —— **已解决**：`app-s2` / `app-s3` 现已各自带 15 个 driver 文件（commit 9cb54fb 从 `app/` 重生成），`cp -R "$OVERLAY/drivers/."` 不再依赖上一次 overlay 的残留。
   注意：那套重生成脚本（`.tmp/make_s2_overlay.sh` / `.tmp/make_s3_overlay.sh`）**不含**本轮的 SED 块，重跑会把 `app_main.cpp` 退回“只调 poll”的版本；要重跑请先把它加进脚本，否则等于撤销 §3 的修正。
4. **`matter-s2-sleep/README.md` 等文档写的 “Matter Sleepy End Device（SED）”** 已在本轮改成 “Thread 层 SED（MTD child + rx-off + data poll）”。
