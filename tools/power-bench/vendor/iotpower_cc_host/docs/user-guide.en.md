# User manual: how to use the power consumption monitoring software

> For end users. Engineering implementation details are in [`protocol.en.md`](protocol.en.md), [`api.md`](api.md), and [`session-guide.en.md`](session-guide.en.md);
> UI design specifications are in [`design/ui-spec.md`](design/ui-spec.md).

## 0. Wiring

Connect the IoT Power CC **PC port** (not the output port) to the computer with a data cable; the screen lighting up is sufficient.
Connect the device under test in series on the CC's input/output path so that the current passes through it.

> The device is WinUSB-exclusive: if the official client or any `iot-power-cc-monitor.exe` is running, you will get “device busy.”
> Close them first; if that still fails, run `python tools\reset_device.py`; if it still fails, unplug and replug once.

## 1. Three usage modes, chosen as needed

| Scenario | How to do it |
| --- | --- |
| Watch while recording (recommended) | Double-click `run.bat` → live waveform in the dashboard + automatic writing to disk |
| Run unattended for several days, without viewing the UI | `python -m src.presentation.cli --monitor --seconds 0` |
| Only want to watch what someone else is measuring | `run.bat` (automatically enters “watch mode” if an existing capture endpoint is detected) or `--watch` |

## 2. Dashboard: what is happening now

- **Accumulated energy** (large text): `Wh`, with `mWh / J` below — this is the core number for long-duration measurements
- Right side: run time, average power, interruption count
- Live: voltage / current / power / peak current / voltage range
- Below: voltage and current waveforms for the last 10 s (min/max envelope; short pulses are not lost)
- Bottom status bar: sampling rate, dropped packets, current session ID, bus publish/drop counts

Buttons: `Open log directory`, `History`, `Save checkpoint`, `Reset and restart accumulation`

## 3. History: what I measured before

Click “History” to open the session table:

| Column | Meaning |
| --- | --- |
| Session ID | `20261206-045143-9677` (year-month-day-hour-minute-second-random) |
| Name | Name specified by `--name` at startup |
| Start time / duration / energy / row count | Session overview; for an in-progress session, reads the checkpoint to display **live energy** |
| End reason | `manual` / `auto_stop` / `device_lost` / `in progress` |

Actions:

- **Double-click** or click “Analyze” → generate an analysis report
- **Ctrl-select two rows** and click “Compare A/B” → produce a comparison table (the one selected first is A)
- “View report” → basic summary report
- “Open session directory” → directly view the raw CSV
- “Battery-life estimate” → enter battery capacity in mAh; subsequent analyses/reports will include battery life

## 4. Analysis: what happened during this period

The report includes:

1. **Overview** — duration, accumulated energy, average/peak power, voltage and current ranges
2. **Duty cycle and split** — how much time and energy are spent active vs. standby
   (when the load is essentially constant, it is judged as 100% duty cycle to avoid misclassifying “always on” as “mostly sleeping”)
3. **Periodic behavior identification** — how many events are detected, the period, the jitter, and the energy per event in mJ
   (used to find the cadence of BLE advertising, sensor polling, and screen refresh)
4. **Interval statistics** — energy, charge, and peak-to-peak current over the full run
5. **Current distribution** — which current range the main peak is in (to determine “sleep-state-dominated” or “active-state-dominated”)
6. **Battery-life estimate** — battery capacity ÷ average current

Command-line equivalent:

```bat
python -m src.presentation.cli --analyze latest --battery-mah 2000
```

## 5. Comparison: which is more power-efficient, A or B

```bat
python -m src.presentation.cli --compare latest prev
```

Outputs a difference table (`(B−A)/|A|×100%`) + better/worse + a one-sentence conclusion.

**Important semantics**: when the two measurement durations differ by more than 25%, **accumulated energy is downgraded to a reference item** —
measuring for 6 minutes of course yields more energy than measuring for 8 seconds; that is not “using more power.” In that case, look at **average power/average current**.

## 6. Automatic start / automatic stop

```bat
:: Start recording only after current ≥ 50 mA for 3 s; stop automatically after current < 5 mA for 10 s
python -m src.presentation.cli --monitor --auto-start-ma 50 --auto-stop-ma 5
```

Suitable for scenarios where measurement should “start automatically as soon as the device powers on,” without manual stopwatch timing.

## 7. Where the data is and how big it is

```
out/sessions/<run_id>/
├── meta.json                device, firmware, calibration, start/end time, end reason, summary
├── samples-YYYYMMDD.csv     one row per second (13 columns), about 12 MB/day
├── checkpoint.json          accumulated-energy checkpoint (atomic write every 10 s)
├── events.jsonl             timeline
├── report.md / analysis.md  generated reports
└── report-per-minute.csv    minute-level aggregation (feed to Excel/Grafana)
```

## 8. FAQ

| Symptom | Resolution |
| --- | --- |
| “Device is busy” | Close the official client/monitoring program; `python tools\reset_device.py`; unplug and replug |
| The numbers stay at 0 | Confirm that the device-under-test current really passes through the CC; check whether “peak current” moves |
| The interruption count keeps rising | USB is unstable or being preempted; switch to a USB port connected directly to the motherboard |
| Want to see the 10 kHz raw waveform | `--record out\x.csv --seconds 30 --decimate 1` (not in the session directory; the file is large) |
| Want to restart accumulation | Click “Reset and restart accumulation” or use `--reset` (the old session closes out normally and is retained) |

## 9. Accuracy boundaries (stated honestly)

- Calibration coefficients are reported by the device itself, differ per unit, and are re-read by the program on every connection
- The measured no-load floor is about `6 mV / 0.12 µA`
- **Not compared against a standard source**: suitable for relative comparisons (A/B, regression, trend), not suitable as a metrology instrument
