#!/usr/bin/env python3
"""Validate the results contract for every cell output (主控 硬性要求).

Checks per results CSV:
  * name matches `<exp>_<YYYYMMDD-HHMM>_samples.csv`
  * exactly one CSV per experiment prefix
  * columns exactly `date,clock,t_s,v_V,i_mA,p_mW`
  * rows >= --min-rows (default 18000 = 30 min at 10 Hz)
  * t_s strictly increasing on a constant grid (0.100 s for the 10 Hz view, uniform
    modal step for a high-rate archive)
  * clock/date parse as `YYYY-MM-DD HH:MM:SS.mmm`, strictly increasing, one per row

Contract gates from results/README.md are opt-in flags so archived tables keep working:

  --min-rate-hz <n>          gate 1: measured archive rate must be >= n (sleepy cells: 100)
  --max-idle-min-ma <n>      gate 4: sleepy cells must prove a raw sleep floor < n mA (0.05)
  --sleepy                   shorthand for --max-idle-min-ma 0.05
  --csv-instantaneous        gate 4 fallback: treat the CSV's current column as instantaneous samples
  --require-phase            gate 2: metadata must record phase.mode / phase.poll_s [/ phase.offset_s]
                             accepted modes: poll-aligned | non-integer-ratio | multi-poll-average.
                             multi-poll-average = no GPIO marker on the meter, so the window covers
                             whole polls (phase averaged) instead of a poll-boundary alignment;
                             `tools/capture/phase.py` writes it and keeps offset_s null.
  --require-supply           gate 3: the session's supply.json must exist and PASS
  --session <dir>            explicit session dir for a results CSV when it cannot be located
  --allow-local-clock        accept date/clock anchored to the instrument's own clock

A table built while offline (`network_time.py build --anchor --allow-local-clock`) carries an
anchor sidecar `<table>.anchor.json` with `anchor.mode = "local-clock"` and
`ntp_offset_s = null`. Those timestamps are NOT network time, so the default verdict refuses
them; `--allow-local-clock` is the explicit opt-in.

Gate 4 (sleep) is raw-first: the power-bench session `meta.json` carries `totals.i_min`, the floor
measured on the 10 kHz stream (unit A, multiplied by 1000 here). A bucket-averaged CSV can never satisfy
"< 0.05 mA" -- a true deep-sleep cell archives at 0.158 mA -- so without that raw proof the gate FAILS with
`cannot prove sleep` instead of passing a bucket average. `meta.json` is looked for next to the CSV
(power-bench session layout), then in the located session dir; the verdict line names which one spoke
(`source=sibling meta.json` / `source=session_dir=<path>`). A CSV with an instantaneous sample
column (`i_instant`, `current_instant`, `i_raw`, `current_raw`, `i_sample`, `current_sample`) or
`--csv-instantaneous` is judged on its own minimum and says `(csv instantaneous)`.
The raw floor proves the cell touched the sleep floor at some instant, not that the whole window slept:
Sleepy-cell acceptance also requires avg < 1 mA and poll_profile reports the duty/event shape.

`--check-session <dir>` audits a capture session itself (metadata phase + supply.json + archived rate /
raw sleep floor) without the results-file naming contract; archived sessions that predate the phase
field report `PENDING`, which is expected and is what the flag is for.

    python tools/capture/validate_results.py                     # all results/*.csv
    python tools/capture/validate_results.py results/x.csv --min-rows 18000
    python tools/capture/validate_results.py results/x.csv --session <dir> --min-rate-hz 100 --sleepy --require-phase --require-supply
    python tools/capture/validate_results.py --check-session _scratch/pb-out/sessions/<id> --require-phase --sleepy
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIELDS = ["date", "clock", "t_s", "v_V", "i_mA", "p_mW"]
NAME_RE = re.compile(r"^(?P<exp>[a-z0-9-]+)_(?P<stamp>\d{8}-\d{4})_samples\.csv$")
MIN_ROWS = 18000
GRID_S = 0.100
GRID_TOL_S = 0.0005
HIGH_RATE_HZ = 10.5
SLEEP_I_MIN_MA = 0.05
RATE_COLUMNS = ("t_s", "time_s", "elapsed_s", "time")
CURRENT_COLUMNS = (("i_mA", 1.0), ("current_a", 1000.0), ("i_avg", 1000.0))
INSTANT_COLUMNS = (("i_instant", 1.0), ("current_instant", 1000.0), ("i_raw", 1.0),
                   ("current_raw", 1000.0), ("i_sample", 1.0), ("current_sample", 1000.0))
PHASE_MODES = {
    "poll-aligned": "poll-aligned",
    "aligned": "poll-aligned",
    "non-integer-ratio": "non-integer-ratio",
    "non-integer": "non-integer-ratio",
    "multi-poll-average": "multi-poll-average",
    "multi_poll_average": "multi-poll-average",
}
SESSION_ROOT = ROOT / "_scratch" / "pb-out" / "sessions"
CONTRACT = ROOT / "experiment.yaml"
ANCHOR_SIDECAR_SUFFIX = ".anchor.json"
LOCAL_CLOCK_MODES = ("local-clock", "local_clock", "local")


def read_table(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def numeric(values: list[str]) -> list[float] | None:
    try:
        return [float(value) for value in values]
    except (TypeError, ValueError):
        return None


def measure_rate(fields: list[str], rows: list[dict]) -> tuple[float, float, str] | None:
    """(rate_hz, span_s, source_column) from a time column, else rows / wall-clock span."""
    for column in RATE_COLUMNS:
        if column not in fields:
            continue
        values = numeric([row.get(column, "") for row in rows])
        if not values or len(values) < 2:
            continue
        span = values[-1] - values[0]
        if span <= 0:
            continue
        return (len(values) - 1) / span, span, column
    if "date" in fields and "clock" in fields:
        stamps: list[datetime] = []
        for row in rows:
            try:
                stamps.append(datetime.strptime(f"{row['date']} {row['clock']}", "%Y-%m-%d %H:%M:%S.%f"))
            except (KeyError, ValueError):
                return None
        span = (stamps[-1] - stamps[0]).total_seconds()
        if span > 0:
            return len(rows) / span, span, "date+clock"
    return None


def inspect_table(path: Path) -> dict:
    fields, rows = read_table(path)
    info: dict = {"path": path, "fields": fields, "rows": rows, "count": len(rows),
                  "rate_hz": None, "span_s": None, "rate_source": None,
                  "i_min": None, "i_avg": None}
    measured = measure_rate(fields, rows)
    if measured:
        info["rate_hz"], info["span_s"], info["rate_source"] = measured
    for column, scale in CURRENT_COLUMNS:
        if column not in fields:
            continue
        currents = numeric([row.get(column, "") for row in rows])
        if currents:
            info["i_column"] = column
            info["i_min"] = min(currents) * scale
            info["i_avg"] = sum(currents) / len(currents) * scale
            break
    return info


def grid_problem(name: str, steps: list[float], high_rate: bool) -> str | None:
    if not steps:
        return None
    if high_rate:
        modal = Counter(round(step, 4) for step in steps).most_common(1)[0][0]
        tolerance = max(GRID_TOL_S, modal * 0.05)
        bad = Counter(step for step in steps if abs(step - modal) > tolerance)
        if bad:
            return (f"{name}: {sum(bad.values())} rows break the uniform {modal:.3f} s grid "
                    f"(examples {list(bad)[:3]})")
        return None
    bad = Counter(step for step in steps if abs(step - GRID_S) > GRID_TOL_S)
    if bad:
        return (f"{name}: {sum(bad.values())} rows deviate from a 0.100 s step "
                f"(examples {list(bad)[:3]})")
    return None


def stamp_problem(name: str, rows: list[dict]) -> str | None:
    stamps: list[datetime] = []
    for index, row in enumerate(rows):
        try:
            stamps.append(datetime.strptime(f"{row['date']} {row['clock']}", "%Y-%m-%d %H:%M:%S.%f"))
        except (KeyError, ValueError):
            return (f"{name}: row {index + 1} has an unparseable date/clock "
                    f"({row.get('date')!r} {row.get('clock')!r})")
    if len({stamp for stamp in stamps}) != len(stamps):
        return f"{name}: duplicate timestamps ({len(stamps) - len(set(stamps))})"
    if any(b <= a for a, b in zip(stamps, stamps[1:])):
        return f"{name}: timestamps are not strictly increasing"
    return None


def validate(path: Path, min_rows: int, *, min_rate_hz: float | None = None,
             stats: dict | None = None, allow_local_clock: bool = False) -> list[str]:
    problems: list[str] = []
    info = stats if stats is not None else inspect_table(path)
    fields = info["fields"]
    rows = info["rows"]
    name = path.name

    if not NAME_RE.match(name):
        problems.append(f"{name}: file name does not match <exp>_<YYYYMMDD-HHMM>_samples.csv")
    if fields != FIELDS:
        problems.append(f"{name}: columns {fields} != {FIELDS}")
        return problems
    if len(rows) < min_rows:
        problems.append(f"{name}: {len(rows)} rows < {min_rows}")
    problems += anchor_problems(name, path, allow_local_clock)

    rate = info.get("rate_hz")
    if min_rate_hz is not None:
        if rate is None:
            problems.append(f"{name}: cannot measure the archive rate (no time / date+clock column) "
                            f"but --min-rate-hz {min_rate_hz:g} was requested")
        elif rate < min_rate_hz:
            problems.append(f"{name}: measured {rate:.2f} Hz < --min-rate-hz {min_rate_hz:g} "
                            f"(sleepy cells need >=100 Hz archive or the raw 10 kHz stream)")

    steps: list[float] = []
    previous: float | None = None
    for index, row in enumerate(rows):
        try:
            t_s = float(row["t_s"])
        except (TypeError, ValueError):
            problems.append(f"{name}: row {index + 1} has a non-numeric t_s")
            steps = []
            break
        if previous is not None:
            steps.append(round(t_s - previous, 3))
        previous = t_s
    high_rate = (rate is not None and rate > HIGH_RATE_HZ) or (min_rate_hz or 0) > HIGH_RATE_HZ
    grid = grid_problem(name, steps, high_rate)
    if grid:
        problems.append(grid)

    stamp = stamp_problem(name, rows)
    if stamp:
        problems.append(stamp)
    return problems


def load_json(path: Path) -> dict | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def find_anchor(table: Path) -> tuple[dict | None, Path | None]:
    """Anchor provenance of the date/clock columns: `<table>.anchor.json` (network_time)."""
    candidates = [table.with_name(f"{table.stem}{ANCHOR_SIDECAR_SUFFIX}"),
                  table.with_suffix(".json")]
    for path in candidates:
        if not path.is_file():
            continue
        payload = load_json(path)
        if not isinstance(payload, dict):
            continue
        anchor = payload.get("anchor")
        if isinstance(anchor, dict) and anchor.get("mode"):
            return anchor, path
    return None, None


def anchor_problems(name: str, table: Path, allow_local_clock: bool) -> list[str]:
    anchor, path = find_anchor(table)
    if anchor is None:
        return []
    mode = str(anchor.get("mode")).strip().lower()
    if mode not in LOCAL_CLOCK_MODES or allow_local_clock:
        return []
    note = anchor.get("note") or "instrument local clock, not NTP-corrected"
    return [f"{name}: date/clock are the instrument local clock (anchor={path.name}, "
            f"ntp_offset_s={anchor.get('ntp_offset_s')!r}), not network time - {note}; "
            f"pass --allow-local-clock to accept an uncalibrated clock, or rebuild the "
            f"table with an NTP offset"]


def metadata_paths(path: Path) -> list[Path]:
    parent = path.parent
    candidates = [path.with_suffix(".json")]
    stem = path.stem
    if stem.endswith("_samples"):
        base = stem[: -len("_samples")]
        candidates += [parent / f"{base}.json", parent / f"{base}_meta.json"]
    candidates += [parent / "meta.json", parent / "experiment.json"]
    seen: set[Path] = set()
    found: list[Path] = []
    for candidate in candidates:
        if candidate.is_file() and candidate not in seen:
            seen.add(candidate)
            found.append(candidate)
    return found


def find_phase(paths: list[Path]) -> tuple[dict | None, Path | None, list[str]]:
    problems: list[str] = []
    for path in paths:
        payload = load_json(path)
        if payload is None:
            problems.append(f"{path.name}: unreadable metadata (expected JSON)")
            continue
        phase = payload.get("phase")
        if isinstance(phase, dict):
            return phase, path, problems
    return None, None, problems


def phase_checks(phase: dict, expected_poll_s: float | None = None) -> list[str]:
    problems: list[str] = []
    raw_mode = phase.get("mode")
    mode = PHASE_MODES.get(str(raw_mode).strip().lower()) if isinstance(raw_mode, str) else None
    if mode is None:
        problems.append(f"phase.mode {raw_mode!r} not recognized "
                        f"(expected one of {sorted(set(PHASE_MODES))})")
    poll_value: float | None = None
    raw_poll = phase.get("poll_s")
    try:
        poll_value = float(raw_poll)
    except (TypeError, ValueError):
        problems.append(f"phase.poll_s {raw_poll!r} is not a number")
    else:
        if poll_value <= 0:
            problems.append(f"phase.poll_s {poll_value:g} is not positive")
            poll_value = None
    if mode == "poll-aligned":
        if "offset_s" not in phase:
            problems.append("phase.mode=poll-aligned requires phase.offset_s "
                            "(seconds from the poll boundary to the first sample)")
        else:
            try:
                float(phase["offset_s"])
            except (TypeError, ValueError):
                problems.append(f"phase.offset_s {phase['offset_s']!r} is not a number")
    if expected_poll_s is not None and poll_value is not None and abs(poll_value - expected_poll_s) > 1e-6:
        problems.append(f"phase.poll_s {poll_value:g} != --poll-s {expected_poll_s:g}")
    return problems


def phase_problems_for_table(path: Path, require: bool, expected_poll_s: float | None) -> tuple[list[str], dict | None, Path | None]:
    candidates = metadata_paths(path)
    phase, source, problems = find_phase(candidates)
    if phase is None:
        where = ", ".join(candidate.name for candidate in candidates) or "none found"
        pending = (f"{path.name}: PENDING phase metadata - no phase block in {where}; record "
                   f"phase.mode + phase.poll_s (+ phase.offset_s) in the session metadata "
                   f"(results/README.md gate 2; archived sessions predate this field)")
        return problems + ([pending] if require else []), None, None
    return problems + phase_checks(phase, expected_poll_s), phase, source


def contract_voltage(path: Path = CONTRACT) -> float | None:
    try:
        import supply_gate

        return float(supply_gate.load_supply(path)["voltage_v"])
    except Exception:  # noqa: BLE001 - the supply contract is optional for the legacy gate
        return None


def locate_session(table: Path, override: Path | None, sessions_root: Path = SESSION_ROOT) -> Path | None:
    if override is not None:
        return override
    if (table.parent / "meta.json").is_file():
        return table.parent
    for path in metadata_paths(table):
        payload = load_json(path)
        if not payload:
            continue
        for key in ("session_dir", "session", "run_id"):
            value = payload.get(key)
            if not isinstance(value, str) or not value:
                continue
            candidate = Path(value)
            if not candidate.is_absolute():
                candidate = sessions_root / value
            if candidate.is_dir():
                return candidate
    return None


def sleep_gate(table: Path, info: dict, threshold: float, *, session: Path | None = None,
               instantaneous: bool = False) -> tuple[list[str], str | None, Path | None]:
    """Gate 4 raw-first: prove the cell reached the 10 kHz floor, not a bucket average.

    The raw floor only proves the cell touched the sleep floor at some instant; the whole-window
    verdict still needs avg < 1 mA plus the poll_profile shape. Returns
    (problems, pass/verdict note, meta path used); the note names the meta that spoke.
    """
    sources: list[Path] = []
    sibling = table.parent / "meta.json"
    if sibling.is_file():
        sources.append(sibling)
    if session is not None:
        session_meta = session / "meta.json"
        if session_meta.is_file() and session_meta not in sources:
            sources.append(session_meta)

    for path in sources:
        payload = load_json(path)
        if payload is None:
            return ([f"{table.name}: sleep gate - {path} is not readable JSON; the raw floor is "
                     f"unknown (no silent pass)"], None, path)
        totals = payload.get("totals")
        raw = totals.get("i_min") if isinstance(totals, dict) else None
        if raw is None:
            return ([f"{table.name}: sleep gate - {path.name} carries no totals.i_min (the 10 kHz "
                     f"raw floor); cannot prove sleep"], None, path)
        try:
            raw_mA = float(raw) * 1000.0
        except (TypeError, ValueError):
            return ([f"{table.name}: sleep gate - totals.i_min {raw!r} in {path.name} is not a "
                     f"number"], None, path)
        origin = "sibling meta.json" if path == sibling else f"session_dir={path.parent}"
        note = (f"sleep gate: raw i_min={raw_mA:.3f} mA "
                f"{'<' if raw_mA < threshold else '>='} {threshold:.3f} mA (10 kHz, meta.json) "
                f"source={origin}")
        if raw_mA >= threshold:
            return ([f"{table.name}: {note} - the cell never reached the raw sleep floor"],
                    note, path)
        return [], note, path

    column = next(((name, scale) for name, scale in INSTANT_COLUMNS if name in info["fields"]), None)
    if column is not None:
        values = numeric([row.get(column[0], "") for row in info["rows"]])
        if not values:
            return ([f"{table.name}: sleep gate - instantaneous column {column[0]!r} has no numeric "
                     f"samples"], None, None)
        raw_mA = min(values) * column[1]
    elif instantaneous and info.get("i_min") is not None:
        raw_mA = info["i_min"]
    else:
        names = " / ".join(name for name, _ in INSTANT_COLUMNS)
        return ([f"{table.name}: sleep gate - cannot prove sleep: no meta.json with totals.i_min "
                 f"(the 10 kHz raw floor) next to the table or in the session dir, and no "
                 f"instantaneous sample column ({names}); a bucket-averaged view cannot be compared "
                 f"with {threshold:g} mA - keep the 10 kHz raw stream or save an instantaneous "
                 f"sample view"], None, None)

    note = (f"sleep gate: raw i_min={raw_mA:.3f} mA "
            f"{'<' if raw_mA < threshold else '>='} {threshold:.3f} mA (csv instantaneous)")
    if raw_mA >= threshold:
        return [f"{table.name}: {note} - the cell never reached the raw sleep floor"], note, None
    return [], note, None


def supply_problems(table: Path, session: Path | None) -> list[str]:
    name = table.name
    if session is None:
        return [f"{name}: supply gate - no session directory located for this table "
                f"(pass --session <dir>); supply.json cannot be checked"]
    supply_path = session / "supply.json"
    if not supply_path.is_file():
        live = "live check unavailable"
        try:
            import supply_gate

            result = supply_gate.gate(session, CONTRACT, write=False)
            live = f"live check {result['verdict']} (deviation {result['deviation_v']:+.3f} V)"
        except Exception as exc:  # noqa: BLE001 - the gate must not crash the validator
            live = f"live check unavailable ({exc})"
        return [f"{name}: supply gate - {session.name}/supply.json missing ({live}); run "
                f"`python tools/capture/supply_gate.py --session {session}` and rerun"]
    payload = load_json(supply_path)
    if payload is None:
        return [f"{name}: supply gate - {supply_path} is not readable JSON"]
    problems: list[str] = []
    if payload.get("verdict") != "PASS":
        problems.append(f"{name}: supply gate - supply.json verdict {payload.get('verdict')!r} != PASS")
    declared = payload.get("declared_voltage_v")
    expected = contract_voltage()
    try:
        stale = expected is not None and declared is not None and abs(float(declared) - expected) > 1e-6
    except (TypeError, ValueError):
        stale = False
    if stale:
        problems.append(f"{name}: supply gate - supply.json was checked against {declared} V but "
                        f"experiment.yaml declares {expected:g} V (stale; rerun supply_gate)")
    return problems


def supply_line(session: Path) -> str:
    supply_path = session / "supply.json"
    if supply_path.is_file():
        payload = load_json(supply_path) or {}
        return (f"supply {payload.get('verdict')} declared={payload.get('declared_voltage_v')} V "
                f"measured={payload.get('measured_median_v')} V")
    try:
        import supply_gate

        result = supply_gate.gate(session, CONTRACT, write=False)
        return (f"supply.json missing (live check {result['verdict']}, "
                f"deviation {result['deviation_v']:+.3f} V)")
    except Exception as exc:  # noqa: BLE001 - informational line only
        return f"supply unknown (live check unavailable: {exc})"


def print_table_line(name: str, info: dict, failing: bool) -> None:
    parts = [f"{name}:", "FAIL" if failing else "OK"]
    parts.append(f"rows={info['count']}")
    if info.get("span_s") is not None:
        parts.append(f"span={info['span_s']:.1f}s")
    if info.get("rate_hz") is not None:
        parts.append(f"rate={info['rate_hz']:.2f}Hz({info['rate_source']})")
    else:
        parts.append("rate=unavailable")
    if info.get("i_min") is not None:
        parts.append(f"I_min={info['i_min']:.3f}mA")
    print("  ".join(parts))


def samples_candidates(session: Path) -> list[Path]:
    for pattern in ("samples-*.csv", "samples.csv"):
        found = sorted(session.glob(pattern))
        if found:
            return found
    return []


def session_samples(session: Path) -> Path | None:
    found = samples_candidates(session)
    return found[0] if found else None


def audit_session(session: Path, args: argparse.Namespace, max_idle: float | None) -> int:
    if not session.is_dir():
        print(f"no such session directory: {session}", file=sys.stderr)
        return 1
    problems: list[str] = []
    print(f"session: {session}")

    metadata = [path for path in (session / "meta.json", session / "experiment.json") if path.is_file()]
    phase, source, phase_meta_problems = find_phase(metadata)
    problems += phase_meta_problems
    if phase is None:
        where = ", ".join(path.name for path in metadata) or "no meta.json / experiment.json"
        print(f"phase     : PENDING - no phase block ({where})")
        if args.require_phase:
            problems.append("PENDING phase metadata - record phase.mode + phase.poll_s "
                            "(+ phase.offset_s) in meta.json (results/README.md gate 2; "
                            "archived sessions predate this field)")
    else:
        print(f"phase     : {phase.get('mode')} poll_s={phase.get('poll_s')} "
              f"offset_s={phase.get('offset_s')} ({source.name})")
        problems += phase_checks(phase, args.poll_s)

    supply_path = session / "supply.json"
    supply_ok = False
    if supply_path.is_file():
        payload = load_json(supply_path) or {}
        print(f"supply    : {payload.get('verdict')} declared={payload.get('declared_voltage_v')} V "
              f"measured={payload.get('measured_median_v')} V ({payload.get('entry')})")
        if payload.get("verdict") != "PASS":
            problems.append(f"supply.json verdict {payload.get('verdict')!r} != PASS")
        else:
            supply_ok = True
    else:
        print("supply    : MISSING supply.json")
        try:
            import supply_gate

            live = supply_gate.gate(session, CONTRACT, write=False)
            print(f"            live check {live['verdict']} "
                  f"(deviation {live['deviation_v']:+.3f} V)")
        except Exception as exc:  # noqa: BLE001
            print(f"            live check unavailable ({exc})")
        if args.require_supply:
            problems.append(f"{session.name}: supply.json missing; run "
                            f"`python tools/capture/supply_gate.py --session {session}`")

    samples = session_samples(session)
    if samples is None:
        if args.min_rate_hz is not None or max_idle is not None:
            problems.append(f"{session.name}: no samples.csv / samples-*.csv to measure rate / I_min")
    else:
        candidates = samples_candidates(session)
        if len(candidates) > 1:
            print(f"            {len(candidates)} sample files in the session: measuring "
                  f"{samples.name} of {', '.join(path.name for path in candidates)} (the >=100 Hz "
                  f"archive sorts first; pass a file directly to measure another one)")
        info = inspect_table(samples)
        print_table_line(samples.name, info, False)
        rate = info.get("rate_hz")
        if args.min_rate_hz is not None:
            if rate is None or rate < args.min_rate_hz:
                problems.append(f"{samples.name}: measured {rate if rate is None else round(rate, 2)} Hz "
                                f"< --min-rate-hz {args.min_rate_hz:g}")
        if max_idle is not None:
            sleep_problems, sleep_note, _ = sleep_gate(samples, info, max_idle, session=session,
                                                       instantaneous=args.csv_instantaneous)
            problems += sleep_problems
            if sleep_note:
                print(sleep_note)

    if problems:
        print("\nCONTRACT VIOLATIONS:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    passed: list[str] = []
    notes: list[str] = []
    if samples is not None:
        passed.append("archive")
    else:
        notes.append("archive not present (no samples.csv)")
    if supply_ok:
        passed.append("supply")
    elif not supply_path.is_file():
        notes.append("supply not verified (no supply.json)")
    if max_idle is not None:
        passed.append("sleep")
    if phase is not None:
        passed.append("phase")
    elif not args.require_phase:
        notes.append("phase not requested (PENDING)")
    line = f"SESSION OK: requested gates passed ({', '.join(passed) if passed else 'none'})"
    if notes:
        line += "; " + "; ".join(notes)
    print(f"\n{line}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--min-rows", type=int, default=MIN_ROWS)
    parser.add_argument("--results-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--min-rate-hz", type=float, default=None,
                        help="gate 1: minimum measured archive rate (sleepy cells: 100)")
    parser.add_argument("--max-idle-min-ma", type=float, default=None,
                        help="gate 4: sleepy cells must prove a raw sleep floor below this (0.05)")
    parser.add_argument("--sleepy", action="store_true", help="shorthand for --max-idle-min-ma 0.05")
    parser.add_argument("--csv-instantaneous", action="store_true",
                        help="gate 4 fallback: treat the CSV current column as instantaneous samples")
    parser.add_argument("--require-phase", action="store_true",
                        help="gate 2: metadata must record the poll phase relation")
    parser.add_argument("--poll-s", type=float, default=None,
                        help="expected poll period, cross-checked against phase.poll_s")
    parser.add_argument("--require-supply", action="store_true",
                        help="gate 3: the session's supply.json must exist and PASS")
    parser.add_argument("--session", type=Path, default=None,
                        help="session directory for a results CSV (when not auto-locatable)")
    parser.add_argument("--allow-local-clock", action="store_true",
                        help="accept date/clock anchored to the instrument local clock "
                             "(anchor.mode=local-clock, no NTP offset); default: FAIL")
    parser.add_argument("--check-session", type=Path, default=None,
                        help="audit a capture session (phase + supply + archive rate / I_min)")
    args = parser.parse_args(argv)

    max_idle = args.max_idle_min_ma
    if args.sleepy and max_idle is None:
        max_idle = SLEEP_I_MIN_MA
    if args.check_session is not None:
        return audit_session(args.check_session, args, max_idle)

    files = args.files or sorted(args.results_dir.glob("*_samples.csv"))
    if not files:
        print("no results CSV found", file=sys.stderr)
        return 1
    if args.session is not None and len(files) > 1:
        print("--session applies to a single results CSV", file=sys.stderr)
        return 1

    by_exp: dict[str, list[Path]] = {}
    for path in files:
        match = NAME_RE.match(path.name)
        by_exp.setdefault(match.group("exp") if match else path.name, []).append(path)
    problems: list[str] = []
    infos: dict[Path, dict] = {}
    for exp, paths in sorted(by_exp.items()):
        if len(paths) > 1:
            problems.append(f"{exp}: {len(paths)} CSVs (contract: exactly one per experiment)")
        for path in paths:
            info = inspect_table(path)
            infos[path] = info
            anchor, anchor_path = find_anchor(path)
            if anchor is not None:
                mode = str(anchor.get("mode")).strip().lower()
                if mode in LOCAL_CLOCK_MODES:
                    state = ("accepted by --allow-local-clock" if args.allow_local_clock
                             else "NOT network time")
                    print(f"{path.name}: clock anchor local-clock ({anchor_path.name}) - {state}")
                else:
                    print(f"{path.name}: clock anchor {mode} "
                          f"offset {anchor.get('ntp_offset_s')} s ({anchor_path.name})")
            problems += validate(path, args.min_rows, min_rate_hz=args.min_rate_hz, stats=info,
                                 allow_local_clock=args.allow_local_clock)
            phase_problems, phase, source = phase_problems_for_table(path, args.require_phase,
                                                                     args.poll_s)
            problems += phase_problems
            if phase is not None:
                print(f"{path.name}: phase {phase.get('mode')} poll_s={phase.get('poll_s')} "
                      f"offset_s={phase.get('offset_s')} ({source.name})")
            elif not args.require_phase:
                print(f"{path.name}: phase PENDING (no phase metadata; legacy table, not gated)")
            session = locate_session(path, args.session)
            if args.require_supply:
                problems += supply_problems(path, session)
            elif session is not None:
                print(f"{path.name}: {supply_line(session)}")
            if max_idle is not None:
                sleep_problems, sleep_note, _ = sleep_gate(
                    path, info, max_idle, session=session,
                    instantaneous=args.csv_instantaneous)
                problems += sleep_problems
                if sleep_note:
                    print(f"{path.name}: {sleep_note}")

    failed = {path for path in files if any(path.name in problem for problem in problems)}
    for path in files:
        print_table_line(path.name, infos[path], path in failed)

    if problems:
        print("\nCONTRACT VIOLATIONS:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    clock_note = "network timestamps"
    for path in files:
        anchor, _ = find_anchor(path)
        if anchor is not None and str(anchor.get("mode")).strip().lower() in LOCAL_CLOCK_MODES:
            clock_note = "instrument local clock (accepted by --allow-local-clock)"
            break
    print(f"\nCONTRACT OK: {len(files)} file(s), >= {args.min_rows} rows, uniform grid, "
          f"{clock_note}, one CSV per experiment")
    return 0


if __name__ == "__main__":
    sys.exit(main())
