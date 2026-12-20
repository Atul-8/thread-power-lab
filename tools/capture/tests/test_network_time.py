import csv
import json
from datetime import datetime

import network_time
import pytest

ARCHIVE_HEADER = [
    "time", "elapsed_s", "v_avg", "v_min", "v_max", "i_avg", "i_min", "i_max",
    "p_avg", "p_max", "energy_mwh", "total_mwh", "samples",
]
TIMES = [
    "2026-12-13 01:58:37.908",
    "2026-12-13 01:58:37.986",
    "2026-12-13 01:58:38.070",
    "2026-12-13 01:58:38.148",
]
TABLE_ROWS = ["0.000", "0.078", "0.156", "0.234"]


def build_session(root, offset_rows=0.0):
    session = root / "20261213-015837-7a80"
    session.mkdir()
    (session / "meta.json").write_text(json.dumps({"run_id": session.name, "started_at": 1797098317.389}))
    with (session / "samples-20261213.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(ARCHIVE_HEADER)
        for index, stamp in enumerate(TIMES):
            writer.writerow([stamp, f"{0.5 + index * 0.078:.3f}", "4.53", "4.5", "4.6",
                             f"{0.0632 + index * 0.0001:.6f}", "0.056", "0.0757", "0.287", "0.34",
                             "0.008", "0.0127", "1000"])
    table = root / "esphome-s1_20261213-0158_samples.csv"
    with table.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(network_time.OLD_FIELDS)
        for index, stamp in enumerate(TABLE_ROWS):
            writer.writerow([f"{float(stamp) + offset_rows:.3f}", "4.53", f"{63.2 + index}", "0.286"])
    return session, table


def read_table(path):
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def stamp_epoch(row):
    return datetime.strptime(f"{row['date']} {row['clock']}", "%Y-%m-%d %H:%M:%S.%f").timestamp()


def test_apply_shifts_each_row_by_measured_offset(tmp_path):
    session, table = build_session(tmp_path)
    result = network_time.apply_table(session, table, offset_s=-2.5428, dry_run=False)

    fields, rows = read_table(table)
    assert fields == network_time.TABLE_FIELDS
    assert fields[:2] == ["date", "clock"]
    assert result["rows"] == len(TIMES) == len(rows)
    for row, stamp in zip(rows, TIMES):
        expected = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S.%f").timestamp() - 2.5428
        assert stamp_epoch(row) == pytest.approx(expected, abs=0.0006)
    assert rows[0]["i_mA"] == "63.2"


def test_clocks_are_individual_per_row(tmp_path):
    session, table = build_session(tmp_path)
    network_time.apply_table(session, table, offset_s=-2.5428, dry_run=False)
    _, rows = read_table(table)
    clocks = [row["clock"] for row in rows]
    assert len(set(clocks)) == len(clocks)
    assert clocks[0] != clocks[1]


def test_apply_keeps_relative_columns_untouched(tmp_path):
    session, table = build_session(tmp_path)
    _, before = read_table(table)
    network_time.apply_table(session, table, offset_s=-1.0, dry_run=False)
    _, after = read_table(table)
    assert [r["t_s"] for r in after] == [r["t_s"] for r in before]


def test_apply_refuses_already_anchored_table(tmp_path):
    session, table = build_session(tmp_path)
    network_time.apply_table(session, table, offset_s=-2.5, dry_run=False)
    with pytest.raises(SystemExit, match="already anchored"):
        network_time.apply_table(session, table, offset_s=-2.5, dry_run=False)


def test_mismatched_table_raises(tmp_path):
    session, table = build_session(tmp_path, offset_rows=30.0)
    with pytest.raises(SystemExit, match="cannot map"):
        network_time.apply_table(session, table, offset_s=-2.5, dry_run=False)


def test_build_writes_native_table_without_grid(tmp_path):
    session, _ = build_session(tmp_path)
    target = tmp_path / "raw_samples.csv"
    info = network_time.samples_table(session, target, grid_s=None)
    fields, rows = read_table(target)
    assert fields == network_time.OLD_FIELDS
    assert info["anchored"] is False
    assert [float(row["t_s"]) for row in rows] == pytest.approx([float(x) for x in TABLE_ROWS])


def test_build_grid_is_uniform_and_zero_order_hold(tmp_path):
    session, _ = build_session(tmp_path)
    target = tmp_path / "grid_samples.csv"
    info = network_time.samples_table(session, target, offset_s=-2.5, warmup_s=0.0,
                                      window_s=0.4, grid_s=0.1)
    fields, rows = read_table(target)
    assert fields == network_time.TABLE_FIELDS
    # Archive spans 0.234 s. The fixed window is 0.4 s -> 4 slots; the shortfall (0.066 s) is
    # inside MAX_HOLD_S, so the last bucket is held instead of dropping the final row (the meter
    # always stops a fraction of a grid step early, which used to cost the 18000-row contract one
    # row on every run).
    assert [float(row["t_s"]) for row in rows] == pytest.approx([0.0, 0.1, 0.2, 0.3])
    assert info["grid_s"] == 0.1
    assert info["native_buckets"] == len(TIMES)
    assert info["max_hold_s"] == pytest.approx(0.066, abs=0.001)
    # archive buckets sit at 0.000 / 0.078 / 0.156 / 0.234 after rebasing: hold the latest <= slot
    assert [row["i_mA"] for row in rows] == ["63.2", "63.3", "63.4", "63.5"]
    anchors = [stamp_epoch(row) for row in rows]
    assert anchors[1] - anchors[0] == pytest.approx(0.1, abs=0.001)


def test_build_does_not_pad_beyond_max_hold(tmp_path):
    session, _ = build_session(tmp_path)
    target = tmp_path / "grid_short.csv"
    # window 1.0 s from 0.234 s of data -> 0.77 s of shortfall, far past MAX_HOLD_S: keep 3 rows.
    network_time.samples_table(session, target, offset_s=-2.5, warmup_s=0.0, window_s=1.0,
                               grid_s=0.1)
    _, rows = read_table(target)
    assert [float(row["t_s"]) for row in rows] == pytest.approx([0.0, 0.1, 0.2])


def test_check_reports_span_and_monotonic_bounds(tmp_path):
    session, table = build_session(tmp_path)
    network_time.apply_table(session, table, offset_s=-2.5, dry_run=False)
    info = network_time.check_table(table)
    assert info["rows"] == 4
    assert info["span_s"] == pytest.approx(0.234, abs=0.001)
    assert info["step_min_s"] > 0
    assert info["distinct_clock"] == 4


def test_check_rejects_backwards_clock(tmp_path):
    session, table = build_session(tmp_path)
    network_time.apply_table(session, table, offset_s=-2.5, dry_run=False)
    fields, rows = read_table(table)
    rows[2]["clock"] = rows[0]["clock"]
    with table.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(SystemExit, match="not strictly increasing"):
        network_time.check_table(table)


def test_build_with_allow_local_clock_marks_the_anchor(tmp_path):
    session, _ = build_session(tmp_path)
    target = tmp_path / "esphome-s1_20261213-0158_samples.csv"

    info = network_time.samples_table(
        session, target, offset_s=None, warmup_s=0.0, window_s=0.4, grid_s=0.1,
        allow_local_clock=True,
    )

    fields, rows = read_table(target)
    assert fields == network_time.TABLE_FIELDS
    assert rows[0]["date"] == "2026-12-13"
    assert rows[0]["clock"] == TIMES[0].split(" ")[1]
    assert info["anchored"] is True
    assert info["anchor"]["mode"] == "local-clock"
    assert info["anchor"]["ntp_offset_s"] is None
    assert "仪表本地钟，未做 NTP 校正" in info["anchor"]["note"]
    sidecar = json.loads(network_time.anchor_sidecar_path(target).read_text(encoding="utf-8"))
    assert sidecar["anchor"]["mode"] == "local-clock"


def test_build_without_an_offset_and_without_the_switch_writes_no_time(tmp_path):
    session, _ = build_session(tmp_path)
    target = tmp_path / "local_samples.csv"

    info = network_time.samples_table(session, target, offset_s=None, warmup_s=0.0, grid_s=0.1)

    fields, _ = read_table(target)
    assert fields == network_time.OLD_FIELDS
    assert info["anchored"] is False
    assert info["anchor"] is None
    assert not network_time.anchor_sidecar_path(target).exists()


def test_apply_requires_an_offset_or_the_switch(tmp_path):
    session, table = build_session(tmp_path)
    with pytest.raises(SystemExit, match="allow-local-clock"):
        network_time.apply_table(session, table, None, dry_run=False)


def test_apply_allow_local_clock_writes_the_clock_and_anchor(tmp_path):
    session, table = build_session(tmp_path)

    result = network_time.apply_table(session, table, None, dry_run=False, allow_local_clock=True)

    fields, rows = read_table(table)
    assert fields == network_time.TABLE_FIELDS
    assert rows[0]["clock"] == TIMES[0].split(" ")[1]
    assert result["offset_applied_s"] == 0.0
    assert result["anchor"]["mode"] == "local-clock"
    sidecar = json.loads(network_time.anchor_sidecar_path(table).read_text(encoding="utf-8"))
    assert sidecar["anchor"]["ntp_offset_s"] is None
    assert "仪表本地钟，未做 NTP 校正" in sidecar["anchor"]["note"]

