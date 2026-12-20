#!/usr/bin/env python3
"""Anchor relative sample tables to network (NTP) time.

The meter archive stores two clocks:
    meta.json:  started_at  = local clock epoch (CMOS, not NTP-synced)
    samples-*.csv: time (local clock), elapsed_s (monotonic since start)
results/*.csv keeps only t_s = elapsed_s - elapsed_first, i.e. no absolute time.

This tool joins each results row back to the archive row it came from, takes that
row's wall clock, corrects it by the measured NTP offset (network - local) and
writes two leading columns: `date` (YYYY-MM-DD) and `clock` (HH:MM:SS.mmm), both in
the machine time zone, network time. They stay separate on purpose: a single ISO
string gets parsed as one datetime value by spreadsheet apps and can be displayed
as a bare identical date for every row.

When the machine is offline there is no NTP offset. `--allow-local-clock` is the explicit
escape hatch: `date`/`clock` are then the instrument's own local clock, the table's anchor
sidecar `<table>.anchor.json` records
`{"anchor": {"mode": "local-clock", "ntp_offset_s": null, "note": "仪表本地钟，未做 NTP 校正"}}`
and `validate_results.py` refuses such a table unless it is also given `--allow-local-clock`
(so an uncalibrated clock can never be mistaken for network time later).

Subcommands
    offset                      measure NTP offset now -> JSON
    build  --session DIR --file <csv> [--anchor] [--allow-local-clock]
                                meter archive -> results table (adds date/clock when --anchor)
    apply  --session DIR --file <csv> [--offset-s N | --allow-local-clock]
                                add date/clock to a table that only has t_s
    check  --file <csv>         monotonic / spacing / format assertions
"""
from __future__ import annotations

import argparse
import csv
import json
import socket
import statistics
import struct
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NTP_EPOCH_DELTA = 2208988800
DEFAULT_SERVERS = (
    "ntp.aliyun.com",
    "ntp.tencent.com",
    "cn.pool.ntp.org",
    "time.cloudflare.com",
    "time.windows.com",
)
MATCH_TOL_S = 0.002
GRID_S = 0.1
MAX_HOLD_S = 0.25  # the table may hold the newest bucket this long to fill the last window slot
OLD_FIELDS = ["t_s", "v_V", "i_mA", "p_mW"]
TIME_FIELDS = ["date", "clock"]
TABLE_FIELDS = TIME_FIELDS + OLD_FIELDS
ANCHOR_NTP = "ntp"
ANCHOR_LOCAL = "local-clock"
LOCAL_CLOCK_NOTE = "仪表本地钟，未做 NTP 校正"


def anchor_metadata(mode: str, offset_s: float | None) -> dict:
    """Provenance block for the date/clock columns (goes into `<table>.anchor.json`)."""
    if mode == ANCHOR_LOCAL:
        return {"mode": ANCHOR_LOCAL, "ntp_offset_s": None,
                "note": f"{LOCAL_CLOCK_NOTE}（offline: no NTP offset; --allow-local-clock）"}
    value = float(offset_s)
    return {"mode": ANCHOR_NTP, "ntp_offset_s": round(value, 6),
            "note": f"network time = instrument local clock {value:+.6f} s (NTP offset)"}


def resolve_anchor(offset_s: float | None,
                   allow_local_clock: bool) -> tuple[str | None, dict | None]:
    """(mode, anchor) for the date/clock columns; (None, None) means 'no absolute time'."""
    if offset_s is not None:
        return ANCHOR_NTP, anchor_metadata(ANCHOR_NTP, offset_s)
    if allow_local_clock:
        return ANCHOR_LOCAL, anchor_metadata(ANCHOR_LOCAL, None)
    return None, None


def anchor_sidecar_path(table: Path) -> Path:
    table = Path(table)
    return table.with_name(f"{table.stem}.anchor.json")


def write_anchor_sidecar(table: Path, anchor: dict) -> Path:
    path = anchor_sidecar_path(table)
    path.write_text(json.dumps({"anchor": anchor}, indent=1, ensure_ascii=False),
                    encoding="utf-8")
    return path


def query_ntp(host: str, timeout: float = 3.0) -> tuple[float, float] | None:
    """Return (offset_s, rtt_s); offset follows NTP convention = network - local."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(b"\x1b" + 47 * b"\x00", (host, 123))
        sent = time.time()
        data, _ = sock.recvfrom(48)
        arrived = time.time()
    except OSError:
        return None
    finally:
        sock.close()
    if len(data) < 48:
        return None
    words = struct.unpack("!12I", data[:48])
    stratum = (words[0] >> 16) & 0xFF
    if stratum in (0, 16) or words[10] == 0 or words[8] == 0:
        return None
    receive = words[8] + words[9] / 2**32 - NTP_EPOCH_DELTA
    originate = words[10] + words[11] / 2**32 - NTP_EPOCH_DELTA
    offset = ((originate - sent) + (receive - arrived)) / 2.0
    rtt = (arrived - sent) - (receive - originate)
    return offset, rtt


def measure_offset(servers: tuple[str, ...], per_server: int, timeout: float) -> dict:
    """Median of per-server best (lowest RTT) offsets; negative = local clock is ahead."""
    per: dict[str, dict] = {}
    for host in servers:
        best: tuple[float, float] | None = None
        for _ in range(per_server):
            got = query_ntp(host, timeout)
            if got and (best is None or got[1] < best[1]):
                best = got
        if best:
            per[host] = {"offset_s": round(best[0], 6), "rtt_ms": round(best[1] * 1000, 1)}
    if len(per) < 2:
        raise SystemExit(f"NTP unusable: only {len(per)}/{len(servers)} servers answered {sorted(per)}")
    offsets = [v["offset_s"] for v in per.values()]
    spread = max(offsets) - min(offsets)
    return {
        "offset_s": round(statistics.median(offsets), 6),
        "spread_s": round(spread, 6),
        "per_server": per,
        "measured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def read_rows(path: Path) -> tuple[list[str], list[dict]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def replace_locked(tmp: Path, target: Path, attempts: int = 10, wait_s: float = 0.5) -> None:
    """Atomic replace that survives a viewer holding the file open for a moment."""
    for attempt in range(1, attempts + 1):
        try:
            Path(tmp).replace(target)
            return
        except PermissionError as exc:
            if attempt == attempts:
                raise SystemExit(
                    f"cannot write {target}: file is open in another program "
                    f"({exc.__class__.__name__}); close it (Excel/WPS/预览) and rerun"
                ) from exc
            time.sleep(wait_s)


def parse_local(raw: str) -> float:
    """Parse the meter's naive local wall clock string into epoch seconds."""
    return datetime.strptime(raw.strip(), "%Y-%m-%d %H:%M:%S.%f").timestamp()


def load_archive(session: Path) -> list[tuple[float, float]]:
    """Archive rows as (elapsed_s, local_epoch) sorted by elapsed."""
    return [(row["elapsed"], row["local_epoch"]) for row in archive_rows(session)]


def local_stamp(epoch_utc: float) -> tuple[str, str]:
    """Epoch -> (date, clock) in the machine time zone; split so no viewer can collapse them."""
    local = datetime.fromtimestamp(epoch_utc, timezone.utc).astimezone()
    return local.strftime("%Y-%m-%d"), local.strftime("%H:%M:%S.%f")[:-3]


def stamp_to_epoch(row: dict) -> float:
    return datetime.strptime(f"{row['date']} {row['clock']}", "%Y-%m-%d %H:%M:%S.%f").timestamp()


def join_exact(rows: list[dict], archive: list[tuple[float, float]], base_elapsed: float) -> list[float]:
    """Map each table row to the archive local epoch of the row it was derived from."""
    index = {round(elapsed, 3): epoch for elapsed, epoch in archive}
    out: list[float] = []
    misses = 0
    for row in rows:
        elapsed = round(float(row["t_s"]) + base_elapsed, 3)
        epoch = index.get(elapsed)
        if epoch is None:
            miss = min(archive, key=lambda r: abs(r[0] - elapsed))
            if abs(miss[0] - elapsed) > MATCH_TOL_S:
                raise SystemExit(
                    f"cannot map t_s={row['t_s']} (elapsed {elapsed}) to archive; "
                    f"nearest {miss[0]} is {abs(miss[0] - elapsed) * 1000:.1f} ms away"
                )
            epoch = miss[1]
            misses += 1
        out.append(epoch)
    if misses:
        print(f"note: {misses}/{len(rows)} rows matched by nearest neighbour", file=sys.stderr)
    return out


def check_table(path: Path) -> dict:
    fields, rows = read_rows(path)
    if not fields:
        raise SystemExit(f"empty table: {path}")
    steps = []
    stamps: list[datetime] = []
    if "clock" in fields:
        stamps = [datetime.strptime(f"{r['date']} {r['clock']}", "%Y-%m-%d %H:%M:%S.%f") for r in rows]
        steps = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])]
        if min(steps) <= 0:
            raise SystemExit(f"clock column not strictly increasing (min step {min(steps):+.4f}s)")
    info = {
        "rows": len(rows),
        "fields": fields,
        "first": f"{rows[0]['date']} {rows[0]['clock']}" if stamps else rows[0]["t_s"],
        "last": f"{rows[-1]['date']} {rows[-1]['clock']}" if stamps else rows[-1]["t_s"],
        "span_s": round(float(rows[-1]["t_s"]) - float(rows[0]["t_s"]), 3),
        "step_min_s": round(min(steps), 4) if steps else None,
        "step_max_s": round(max(steps), 4) if steps else None,
        "distinct_clock": len({r["clock"] for r in rows}) if stamps else None,
    }
    if "i_mA" in fields:
        currents = [float(r["i_mA"]) for r in rows]
        info["i_avg_mA"] = round(sum(currents) / len(currents), 3)
    return info


def archive_rows(session: Path) -> list[dict]:
    """Meter archive -> rows with elapsed_s, local epoch, V, mA, mW."""
    rows: list[dict] = []
    for path in sorted(Path(session).glob("samples-*.csv")):
        with path.open("r", encoding="utf-8", newline="") as handle:
            for raw in csv.DictReader(handle):
                try:
                    rows.append({
                        "elapsed": float(raw["elapsed_s"]),
                        "local_epoch": parse_local(raw["time"]),
                        "v": float(raw["v_avg"]),
                        "i": float(raw["i_avg"]) * 1000.0,
                        "p": float(raw["p_avg"]) * 1000.0,
                    })
                except (KeyError, ValueError):
                    continue
    rows.sort(key=lambda r: r["elapsed"])
    if not rows:
        raise SystemExit(f"no archive rows in {session}")
    return rows


def samples_table(session: Path, target: Path, offset_s: float | None = None,
                  warmup_s: float = 0.0, window_s: float | None = None,
                  grid_s: float | None = GRID_S,
                  allow_local_clock: bool = False) -> dict:
    """Archive -> results table on a regular grid, date/clock in network time.

    Legacy 10 Hz sessions are not on a regular grid (bucket spacing 0.014-0.229 s, mean 0.1 s);
    sessions captured with `--archive-hz 100` carry the meter's sample clock (0.01 s steps). So a
    plain dump cannot be treated as a fixed rate. With grid_s the table is rebuilt on a fixed
    {grid_s} grid; each slot takes the most recent archived bucket (zero-order hold, no
    interpolation), which also makes the window average duration weighted.

    warmup_s drops the leading part of the run (default 0: the archive already starts at the
    measurement window); window_s keeps at most that many seconds after the warmup.

    allow_local_clock writes date/clock from the instrument's own clock when there is no NTP
    offset, and records that in the anchor sidecar instead of passing it off as network time.
    """
    rows = archive_rows(session)
    start = rows[0]["elapsed"]
    kept = [row for row in rows if row["elapsed"] - start >= warmup_s]
    if not kept:
        raise SystemExit(f"warmup {warmup_s}s drops every archived row in {session}")
    base = kept[0]["elapsed"]
    if window_s is not None:
        kept = [row for row in kept if row["elapsed"] - base <= window_s]
    anchor_mode, anchor = resolve_anchor(offset_s, allow_local_clock)
    effective_offset = 0.0 if anchor_mode == ANCHOR_LOCAL else float(offset_s or 0.0)
    write_time = anchor_mode is not None
    payload: list[dict] = []
    base_epoch = kept[0]["local_epoch"]
    if grid_s:
        span_slots = int((kept[-1]["elapsed"] - base) / grid_s) + 1
        if window_s:
            # A run always ends a fraction of a grid step before the nominal window (the meter
            # stops between buckets), which used to cost the contract one row. Build the fixed
            # window and let the last slot hold the newest bucket (zero-order hold, bounded by
            # MAX_HOLD_S) instead of shrinking the table.
            wanted = int(round(window_s / grid_s))
            slots = wanted if (span_slots < wanted
                               and (wanted - span_slots) * grid_s <= MAX_HOLD_S) else min(
                wanted, span_slots)
        else:
            slots = span_slots
        index = 0
        held = 0.0
        for slot in range(slots):
            t_s = round(slot * grid_s, 3)
            while index + 1 < len(kept) and kept[index + 1]["elapsed"] - base <= t_s:
                index += 1
            row = kept[index]
            held = max(held, t_s - (row["elapsed"] - base))
            body = {
                "t_s": t_s,
                "v_V": round(row["v"], 4),
                "i_mA": round(row["i"], 3),
                "p_mW": round(row["p"], 3),
            }
            if write_time:
                body["date"], body["clock"] = local_stamp(
                    base_epoch + t_s + effective_offset)
            payload.append(body)
    else:
        for row in kept:
            body = {
                "t_s": round(row["elapsed"] - base, 3),
                "v_V": round(row["v"], 4),
                "i_mA": round(row["i"], 3),
                "p_mW": round(row["p"], 3),
            }
            if write_time:
                body["date"], body["clock"] = local_stamp(
                    row["local_epoch"] + effective_offset)
            payload.append(body)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=TABLE_FIELDS if write_time else OLD_FIELDS)
        writer.writeheader()
        writer.writerows(payload)
    replace_locked(tmp, target)
    sidecar = write_anchor_sidecar(target, anchor) if write_time else None
    return {
        "file": str(target.relative_to(ROOT)) if target.is_relative_to(ROOT) else str(target),
        "rows": len(payload),
        "grid_s": grid_s,
        "native_buckets": len(kept),
        "max_hold_s": round(held, 3) if grid_s else None,
        "dropped_warmup_s": round(base - start, 3),
        "anchored": write_time,
        "anchor": anchor,
        "anchor_file": str(sidecar) if sidecar else None,
        "offset_applied_s": round(effective_offset, 6) if write_time else None,
        "first": f"{payload[0]['date']} {payload[0]['clock']}" if write_time else payload[0]["t_s"],
        "last": f"{payload[-1]['date']} {payload[-1]['clock']}" if write_time else payload[-1]["t_s"],
        "span_s": round(payload[-1]["t_s"] - payload[0]["t_s"], 3),
        "verify": check_table(target),
    }


def apply_table(session: Path, table: Path, offset_s: float | None, dry_run: bool,
                allow_local_clock: bool = False) -> dict:
    fields, rows = read_rows(table)
    if not set(OLD_FIELDS).issubset(fields):
        raise SystemExit(f"{table.name} does not look like a sample table: {fields}")
    if "clock" in fields:
        raise SystemExit(f"{table.name} is already anchored; rebuild it with `build --anchor`")
    meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
    archive = load_archive(session)
    joined = join_exact(rows, archive, archive[0][0])
    anchor_mode, anchor = resolve_anchor(offset_s, allow_local_clock)
    if anchor_mode is None:
        raise SystemExit(
            "no NTP offset: pass --offset-s <seconds> (network - local) or --allow-local-clock "
            "to write the instrument local clock and mark it as uncorrected")
    effective_offset = 0.0 if anchor_mode == ANCHOR_LOCAL else float(offset_s)
    payload = []
    for row, epoch in zip(rows, joined):
        date, clock = local_stamp(epoch + effective_offset)
        payload.append({"date": date, "clock": clock, **{key: row[key] for key in OLD_FIELDS}})
    sidecar = None
    if not dry_run:
        tmp = table.with_suffix(table.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=TABLE_FIELDS)
            writer.writeheader()
            writer.writerows(payload)
        replace_locked(tmp, table)
        sidecar = write_anchor_sidecar(table, anchor)
    return {
        "file": str(table.relative_to(ROOT)) if table.is_relative_to(ROOT) else str(table),
        "session": meta.get("run_id", session.name),
        "rows": len(payload),
        "anchor": anchor,
        "anchor_file": str(sidecar) if sidecar else None,
        "offset_applied_s": round(effective_offset, 6),
        "first": f"{payload[0]['date']} {payload[0]['clock']}",
        "last": f"{payload[-1]['date']} {payload[-1]['clock']}",
        "span_s": round(float(payload[-1]["t_s"]) - float(payload[0]["t_s"]), 3),
        "t_s_first": payload[0]["t_s"],
        "dry_run": dry_run,
        "verify": check_table(table) if not dry_run else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    off = sub.add_parser("offset", help="measure NTP offset now (network - local)")
    off.add_argument("--samples", type=int, default=3, help="queries per server")
    off.add_argument("--timeout", type=float, default=3.0)
    off.add_argument("--servers", nargs="*", default=list(DEFAULT_SERVERS))

    app = sub.add_parser("apply", help="add network-time date/clock columns to a raw table")
    app.add_argument("--session", type=Path, required=True)
    app.add_argument("--file", type=Path, required=True)
    app.add_argument("--offset-s", type=float, default=None, help="skip NTP and use this offset")
    app.add_argument("--allow-local-clock", action="store_true",
                     help="offline: write the instrument local clock and mark it "
                          "anchor.mode=local-clock (not network time)")
    app.add_argument("--dry-run", action="store_true")

    bul = sub.add_parser("build", help="meter archive -> results table (optionally anchored)")
    bul.add_argument("--session", type=Path, required=True)
    bul.add_argument("--file", type=Path, required=True)
    bul.add_argument("--anchor", action="store_true", help="write network-time date/clock")
    bul.add_argument("--offset-s", type=float, default=None, help="skip NTP and use this offset")
    bul.add_argument("--allow-local-clock", action="store_true",
                     help="offline: write the instrument local clock and mark it "
                          "anchor.mode=local-clock (not network time)")
    bul.add_argument("--warmup", type=float, default=60.0, help="drop this many leading seconds")
    bul.add_argument("--window", type=float, default=1800.0, help="keep at most this many seconds (0 = all)")
    bul.add_argument("--grid", type=float, default=GRID_S,
                     help="regular grid in seconds, zero-order hold (0 = keep native buckets)")

    chk = sub.add_parser("check", help="validate a table")
    chk.add_argument("--file", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "build":
        offset_s = None
        allow_local = False
        provenance: dict = {}
        if args.anchor:
            if args.offset_s is not None:
                offset_s = args.offset_s
                provenance = {"offset_source": "cli --offset-s"}
            elif args.allow_local_clock:
                allow_local = True
                provenance = {"offset_source": "local-clock (--allow-local-clock)"}
            else:
                measured = measure_offset(DEFAULT_SERVERS, 3, 3.0)
                offset_s = measured["offset_s"]
                provenance = {"offset_source": "ntp", **measured}
        result = samples_table(args.session, args.file, offset_s,
                               warmup_s=args.warmup,
                               window_s=args.window if args.window > 0 else None,
                               grid_s=args.grid if args.grid > 0 else None,
                               allow_local_clock=allow_local)
        result.update(provenance)
        print(json.dumps(result, indent=1, ensure_ascii=False))
        return 0

    if args.cmd == "offset":
        print(json.dumps(measure_offset(tuple(args.servers), args.samples, args.timeout), indent=1, ensure_ascii=False))
        return 0
    if args.cmd == "check":
        print(json.dumps(check_table(args.file), indent=1, ensure_ascii=False))
        return 0

    offset_s = args.offset_s
    provenance = {"offset_source": "cli --offset-s"}
    if offset_s is None and args.allow_local_clock:
        provenance = {"offset_source": "local-clock (--allow-local-clock)"}
    elif offset_s is None:
        measured = measure_offset(DEFAULT_SERVERS, 3, 3.0)
        offset_s = measured["offset_s"]
        provenance = {"offset_source": "ntp", **measured}
    result = apply_table(args.session, args.file, offset_s, args.dry_run,
                         allow_local_clock=args.allow_local_clock)
    result.update(provenance)
    print(json.dumps(result, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
