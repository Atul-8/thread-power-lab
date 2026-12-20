# power-bench — host-side current capture and accounting

A standalone Python repository used by `thread-power-lab`: it turns "current meter readings" or "vendor-software CSV exports" into
`results/summary.csv` and, per the experimental contract, calculates energy per report, the real overhead after subtracting the baseline, and battery life in days.

## Installation (local venv only; no global install)

```powershell
cd thread-power-lab/tools/power-bench
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[plots]"
```

- When a serial port driver is needed, also add `serial`: `pip install -e ".[plots,serial]"`
- To run only the unit tests: `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`

## Three drivers (config/meters.yaml)

| Driver | Purpose | Configuration |
| --- | --- | --- |
| `manual` | Works through the full flow even without a current meter: manual input of average/peak | None |
| `csv_generic` | Imports a CSV exported by vendor software | `time_column` / `current_column` / units |
| `serial_generic` | Generic serial stream (baud rate + line-format regex) | `port` / `baud` / `line_pattern` |

> Add a dedicated driver only after the current meter model is determined; `serial_stream` only decodes the line format you write in the YAML and does not guess the protocol.

Column-name mapping example for `csv_generic`: if the vendor CSV has `Time(s),Current(mA)`, write
`time_column: "Time(s)"` and `current_column: "Current(mA)"` into `meters.yaml`.

## Commands

### 0. IoT Power CC (AirM2M) — primary capture

The host-side application is not a rewrite: `vendor/iotpower_cc_host/` is the MIT-licensed source of the upstream iotpower_cc_host
(commit `4203267`); this project only adds an adapter layer (`powerbench/iotpower.py`).

```powershell
# Measured 1800 s window (internally starts the vendored monitor with warmup+window)
$env:IDF_VERSION='v6.1.1'
.\.venv\Scripts\powerbench.exe capture --exp th2 --meter iotpower_cc --warmup 60 --window 1800 --round 1

# Long-running monitoring: start the monitor first (0 = run continuously), then import after finishing
.\.venv\Scripts\python.exe -m powerbench.cli capture --exp th2 --meter iotpower_cc --seconds 0
# Or run the vendored CLI directly (recommended for unattended operation)
python -m src.presentation.cli --monitor --seconds 0 --session-dir <repo>/results/sessions --name th2-r1
.\.venv\Scripts\powerbench.exe import --exp th2 --meter iotpower_cc --session <run_dir> --round 1
```

- **Non-blocking**: the vendored `DataHub` uses `put_nowait` for each consumer, and the capture thread only writes to the bus;
  if a consumer stalls, only its own messages are dropped and counted, and the device is not back-pressured.
- **Long-running**: capture thread + per-second flush + atomic checkpoint every 10 s; automatic reconnection after disconnect/replug, and the accumulated total is not reset.
- **Timestamps**: each row of `samples-YYYYMMDD.csv` has local `time` + `elapsed_s`; `meta.json`
  carries `started_at/ended_at` (epoch), and `experiment.json` additionally provides ISO time.
- **Version numbers**: `experiment.json` records the host commit, contract repo commit, firmware variant,
  and `idf_version` (taken from the `IDF_VERSION` environment variable; `unknown` if unset).
- **Experiment name**: `meta.json.name` is the same as the session directory name (`<variant>-r<round>`), while `experiment.json.name`
  stores the full experiment name (e.g. `th2-light-sleep`).

Storage is fixed inside the repository and is not scattered:

```
thread-power-lab/results/sessions/<run_id>/
├── meta.json / checkpoint.json / events.jsonl   # vendored host-side application, unchanged
├── samples-YYYYMMDD.csv                        # per-second aggregation (raw ledger)
├── samples.csv                                 # canonical three columns time_s,voltage_v,current_a
└── experiment.json                             # experiment name/round/version/window/time
thread-power-lab/results/summary.csv            # one row per round (appended)
```

> **Sampling and accuracy**: IoT Power CC samples at 10 kHz raw; the vendored aggregation in this repository has been changed to
> **10 Hz archiving** (1000 raw samples per row, current written to 9 decimal places), so µA-level readings can be retained.
> Absolute accuracy still depends on the meter's own calibration; until metrology-grade calibration is done, only relative comparisons are possible.
> `idle_active.csv` is also output: idle/active average current, power, energy, share, and decision thresholds.

Storage is fixed inside the repository and is not scattered:

```
thread-power-lab/results/sessions/<run_id>/
├── meta.json / checkpoint.json / events.jsonl   # vendored host-side application, unchanged
├── samples-YYYYMMDD.csv                        # 10 Hz aggregation (raw ledger, with millisecond timestamps)
├── samples.csv                                 # canonical three columns time_s,voltage_v,current_a
├── experiment.json                             # experiment name/round/version/window/time
└── idle_active.json                            # idle/active split (with thresholds)
thread-power-lab/results/summary.csv            # one row per round (appended)
thread-power-lab/results/idle_active.csv        # idle vs active comparison (appended)
```

### 1. capture — on-site measurement (manual / file_csv drivers)

```powershell
.\.venv\Scripts\powerbench.exe capture --exp th0 --warmup 60 --window 1800
```

- Prompts for Enter after a 60 s warmup, then captures for 1800 s;
- Prints average/peak in real time (stream drivers), and automatically computes and writes metrics at the end;
- `--exp` accepts `th0` or `th0-always-on`.

After the Enter prompt, the `manual` driver asks for average current and peak current in turn; all other calculations are identical.

### 2. import — offline import

```powershell
.\.venv\Scripts\powerbench.exe import --exp th0 --file vendor_export.csv
```

Uses the same calculation set; the window is taken from the file's time span (can be overridden with `--window`).

### 3. report — summary and comparison plots

```powershell
.\.venv\Scripts\powerbench.exe report
```

Outputs each variant's average, `net_mA` (automatically subtracts the `th6` baseline), µAh/report, and battery life in days, and generates a bar chart at
`plots/comparison.png`.

### 4. marker — GPIO wake-up pulses (th4/th5)

```powershell
.\.venv\Scripts\powerbench.exe marker --exp th4-deep-sleep --file pulse_raw.csv
```

The CSV must contain three columns: time, marker level, and current (default `time_s,marker,current_mA`), and outputs
`results/<exp>_pulse.csv`: `width_ms` and `peak_mA` for each wake-up.

## Output

- `results/<variant>.json`: raw current stream + metadata (timestamps, driver, mode)
- `results/summary.csv`: one row per round, columns
  `variant,avg_mA,peak_mA,energy_mWh,reports,received,measurement_s,notes`
- `results/<exp>_pulse.csv`: wake-up pulses

For two measurement rounds, run capture/import twice; summary automatically appends two rows, and `tools/analyze.py` then aggregates them.

## Metric definitions

- `avg_mA`: average current within the window
- `peak_mA`: peak within the window
- `energy_mWh = avg_mA × voltage × window hours`
- `uAh/report = avg_mA × (120/3600) × 1000` (one report every 120 s)
- `net_mA = avg_mA − th6 baseline`
- `days_1600mah = 1600 / avg_mA / 24`

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

A mirror check of the kind in `tests/test_contract.py` lives in `tests/test_import.py`: when `experiment.yaml` exists in the parent directory,
it verifies that the 120 s / 1800 s / 60 s values in `config/experiments.yaml` match it.
