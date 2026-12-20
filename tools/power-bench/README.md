# power-bench — 上位机电流采集与核算

被 `thread-power-lab` 使用的独立 Python 仓库：把"电流表读数"或"厂商软件导出 CSV"变成
`results/summary.csv`，并按实验契约计算每报能量、扣底噪后的真实开销与续航天数。

## 安装（只用本地 venv，不装全局）

```powershell
cd thread-power-lab/tools/power-bench
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[plots]"
```

- 需要串口驱动时再加 `serial`：`pip install -e ".[plots,serial]"`
- 只跑单元测试：`.\.venv\Scripts\python.exe -m unittest discover -s tests -v`

## 三种驱动（config/meters.yaml）

| 驱动 | 作用 | 配置 |
| --- | --- | --- |
| `manual` | 没有电流表也能走通全流程：人工输入平均/峰值 | 无 |
| `csv_generic` | 导入厂商软件导出的 CSV | `time_column` / `current_column` / 单位 |
| `serial_generic` | 通用串口流（波特率 + 行格式正则） | `port` / `baud` / `line_pattern` |

> 电流表型号确定后再加专用驱动；`serial_stream` 只解码你在 yaml 里写的行格式，不猜协议。

`csv_generic` 的列名映射示例：厂商 CSV 若是 `Time(s),Current(mA)`，把
`time_column: "Time(s)"`、`current_column: "Current(mA)"` 写进 `meters.yaml` 即可。

## 命令

### 0. IoT Power CC（合宙）— 主力采集

上位机不是重写的：`vendor/iotpower_cc_host/` 是上游 iotpower_cc_host
的 MIT 源码（commit `4203267`），本项目只加适配层（`powerbench/iotpower.py`）。

```powershell
# 实测 1800 s 窗口（内部按 warmup+window 启动 vendored monitor）
$env:IDF_VERSION='v6.1.1'
.\.venv\Scripts\powerbench.exe capture --exp th2 --meter iotpower_cc --warmup 60 --window 1800 --round 1

# 长期挂机：先开 monitor（0 = 一直跑），结束后再导入
.\.venv\Scripts\python.exe -m powerbench.cli capture --exp th2 --meter iotpower_cc --seconds 0
# 或直接跑 vendored CLI（推荐无人值守）
python -m src.presentation.cli --monitor --seconds 0 --session-dir <repo>/results/sessions --name th2-r1
.\.venv\Scripts\powerbench.exe import --exp th2 --meter iotpower_cc --session <run_dir> --round 1
```

- **非阻塞**：vendored `DataHub` 对每个消费者用 `put_nowait`，采集线程只写总线；
  某个消费者卡住只丢它自己的消息并计数，不会反压设备。
- **长期**：采集线程 + 每秒 flush + 每 10 s 原子断点；掉线/拔插自动重连，累计不清零。
- **时间戳**：`samples-YYYYMMDD.csv` 每行带本地 `time` + `elapsed_s`；`meta.json`
  带 `started_at/ended_at`（epoch），`experiment.json` 再给 ISO 时间。
- **版本号**：`experiment.json` 记录 host commit、contract repo commit、firmware variant、
  `idf_version`（取 `IDF_VERSION` 环境变量，未设则 `unknown`）。
- **实验名**：`meta.json.name` 与会话目录同名（`<variant>-r<round>`），`experiment.json.name`
  写完整实验名（如 `th2-light-sleep`）。

存储固定在仓库内，不散落：

```
thread-power-lab/results/sessions/<run_id>/
├── meta.json / checkpoint.json / events.jsonl   # vendored 上位机原样
├── samples-YYYYMMDD.csv                        # 秒级聚合（原始账本）
├── samples.csv                                 # 规范三列 time_s,voltage_v,current_a
└── experiment.json                             # 实验名/轮次/版本/窗口/时间
thread-power-lab/results/summary.csv            # 每轮一行（追加）
```

> **采样与精度**：IoT Power CC 原始采样 10 kHz；本仓库的 vendored 聚合已改为
> **10 Hz 存档**（每行 1000 个原始样本，电流写到 9 位小数），µA 级读数可保留。
> 绝对精度仍取决于表本身标定，未做计量级校准前只能做相对比较。
> 同时输出 `idle_active.csv`：空闲/活跃的平均电流、功率、电量、占比与判定阈值。

存储固定在仓库内，不散落：

```
thread-power-lab/results/sessions/<run_id>/
├── meta.json / checkpoint.json / events.jsonl   # vendored 上位机原样
├── samples-YYYYMMDD.csv                        # 10 Hz 聚合（原始账本，含毫秒时间）
├── samples.csv                                 # 规范三列 time_s,voltage_v,current_a
├── experiment.json                             # 实验名/轮次/版本/窗口/时间
└── idle_active.json                            # 空闲/活跃拆分（含阈值）
thread-power-lab/results/summary.csv            # 每轮一行（追加）
thread-power-lab/results/idle_active.csv        # 空闲 vs 活跃对比（追加）
```

### 1. capture — 现场测量（manual / file_csv 驱动）

```powershell
.\.venv\Scripts\powerbench.exe capture --exp th0 --warmup 60 --window 1800
```

- 预热 60 s 后提示回车，正式采集 1800 s；
- 实时打印平均/峰值（流驱动），结束后自动算指标并落盘；
- `--exp` 接受 `th0` 或 `th0-always-on`。

`manual` 驱动在回车后依次询问平均电流与峰值电流，其它计算完全一致。

### 2. import — 离线导入

```powershell
.\.venv\Scripts\powerbench.exe import --exp th0 --file vendor_export.csv
```

同一套计算；窗口取文件时间跨度（可用 `--window` 覆盖）。

### 3. report — 汇总与对比图

```powershell
.\.venv\Scripts\powerbench.exe report
```

输出各变体平均值、`net_mA`（自动减 `th6` 底噪）、µAh/report、续航天数，并在
`plots/comparison.png` 生成柱状图。

### 4. marker — GPIO 唤醒脉冲（th4/th5）

```powershell
.\.venv\Scripts\powerbench.exe marker --exp th4-deep-sleep --file pulse_raw.csv
```

CSV 需含时间、标记电平、电流三列（默认 `time_s,marker,current_mA`），输出
`results/<exp>_pulse.csv`：每次唤醒的 `width_ms` 与 `peak_mA`。

## 输出

- `results/<variant>.json`：原始电流流 + 元数据（时间戳、驱动、模式）
- `results/summary.csv`：每轮一行，列
  `variant,avg_mA,peak_mA,energy_mWh,reports,received,measurement_s,notes`
- `results/<exp>_pulse.csv`：唤醒脉冲

两轮测量就执行两次 capture/import，summary 自动追加两行；`tools/analyze.py` 再汇总。

## 指标定义

- `avg_mA`：窗口内平均电流
- `peak_mA`：窗口内峰值
- `energy_mWh = avg_mA × 电压 × 窗口小时数`
- `uAh/report = avg_mA × (120/3600) × 1000`（120 s 一条上报）
- `net_mA = avg_mA − th6 底噪`
- `days_1600mah = 1600 / avg_mA / 24`

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

`tests/test_contract.py` 式的镜像检查在 `tests/test_import.py` 内：父目录存在
`experiment.yaml` 时，校验 `config/experiments.yaml` 的 120 s / 1800 s / 60 s 与之一致。