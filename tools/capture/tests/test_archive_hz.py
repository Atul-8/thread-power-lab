import csv
import json
from pathlib import Path

import archive_hz
import network_time
import pytest
import validate_results


def read_rows(path):
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def raw_buckets(session):
    _, rows = read_rows(session / "samples-20261214.csv")
    return [(float(row["elapsed_s"]), row) for row in rows]


def holding_bucket(buckets, base, t_s):
    chosen = buckets[0]
    for elapsed, row in buckets:
        if elapsed - base <= t_s + 1e-9:
            chosen = (elapsed, row)
        else:
            break
    return chosen[1]


def test_100hz_archive_is_a_zero_order_hold_on_a_10ms_grid(make_session):
    session = make_session()

    result = archive_hz.build(session, hz=100.0, offset_s=-2.5, poll_s=10.0)

    compact_fields, rows = read_rows(session / "samples-100hz.csv")
    assert compact_fields == ["t_s", "v_V", "i_mA"]
    assert len(rows) == result["expected_rows"]
    assert result["grid_s"] == 0.01
    steps = {round(float(b["t_s"]) - float(a["t_s"]), 6) for a, b in zip(rows, rows[1:])}
    assert steps == {0.01}
    assert result["checks"]["zero_order_hold"]["mismatch"] == 0

    buckets = raw_buckets(session)
    base = buckets[0][0]
    for row in (rows[0], rows[1234], rows[-1]):
        bucket = holding_bucket(buckets, base, float(row["t_s"]))
        assert float(row["v_V"]) == round(float(bucket["v_avg"]), 4)
        assert float(row["i_mA"]) == round(float(bucket["i_avg"]) * 1000.0, 3)

    table_fields, table_rows = read_rows(result["contract_table"])
    assert table_fields == network_time.TABLE_FIELDS
    assert len(table_rows) == len(rows)
    assert {row["clock"] for row in table_rows[:5]} != {"00:00:00.000"}
    assert table_rows[0]["t_s"] == "0.0" or float(table_rows[0]["t_s"]) == 0.0


def test_points_per_poll_and_per_wake_are_reported(make_session):
    currents = [0.00016] * 601
    for index in range(100, 105):
        currents[index] = 0.003
    session = make_session(buckets=601, currents=currents)

    result = archive_hz.build(session, hz=100.0, offset_s=0.0, poll_s=10.0)

    per_poll = result["checks"]["points_per_poll"]
    assert per_poll["windows"] == 6
    assert per_poll["min"] == 1000
    assert per_poll["ok"] is True
    per_wake = result["checks"]["points_per_wake"]
    assert per_wake["wakes"] == 1
    assert per_wake["min_points"] == 50
    assert per_wake["ok"] is True
    assert result["verdict"] == "PASS"


def test_100hz_table_passes_the_rate_gate_while_the_10hz_view_fails(make_session, tmp_path):
    session = make_session()
    result = archive_hz.build(session, hz=100.0, offset_s=0.0, poll_s=10.0)
    slow = archive_hz.build(session, hz=10.0, outdir=tmp_path / "view10hz", offset_s=0.0,
                            poll_s=10.0)

    fast_problems = validate_results.validate(
        Path(result["contract_table"]), 6000, min_rate_hz=100.0)
    slow_problems = validate_results.validate(
        Path(slow["contract_table"]), 600, min_rate_hz=100.0)

    assert fast_problems == []
    assert result["checks"]["rate"]["measured_hz"] == pytest.approx(100.0, abs=0.05)
    assert slow["checks"]["rate"]["measured_hz"] == pytest.approx(10.0, abs=0.05)
    assert any("--min-rate-hz 100" in problem for problem in slow_problems)


def test_missing_anchor_is_an_error_and_nothing_is_fabricated(make_session):
    session = make_session()

    with pytest.raises(archive_hz.ArchiveError) as excinfo:
        archive_hz.build(session, hz=100.0, poll_s=10.0)

    assert "not fabricated" in str(excinfo.value)
    assert not (session / "samples-100hz.csv").exists()


def test_stored_anchor_is_used(make_session):
    session = make_session()
    (session / "network_time.json").write_text(json.dumps({"offset_s": 1.25}))

    result = archive_hz.build(session, hz=100.0, poll_s=10.0)

    assert result["anchor"]["source"] == "network_time.json"
    assert result["anchor"]["offset_s"] == 1.25


def test_sidecar_carries_the_evidence_and_the_rerun_is_stable(make_session):
    session = make_session()
    first = archive_hz.build(session, hz=100.0, offset_s=0.0, poll_s=10.0)
    payload = (session / "samples-100hz.csv").read_bytes()

    second = archive_hz.build(session, hz=100.0, offset_s=0.0, poll_s=10.0)

    assert (session / "samples-100hz.csv").read_bytes() == payload
    assert first["verdict"] == second["verdict"] == "PASS"
    sidecar = json.loads((session / "archive-100hz.json").read_text(encoding="utf-8"))
    assert sidecar["checks"]["rate"]["ok"] is True
    assert sidecar["poll_source"] == "cli --poll-s"


def test_poll_period_comes_from_the_phase_block(make_session):
    session = make_session(variant="th2")
    phase_block = {"mode": "multi-poll-average", "poll_s": 60.0, "offset_s": None,
                   "polls_in_window": 30, "note": "test"}
    meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
    meta["phase"] = phase_block
    (session / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")

    result = archive_hz.build(session, hz=100.0, offset_s=0.0)

    assert result["poll_s"] == 60.0
    assert result["poll_source"] == "session meta.json phase.poll_s"
    assert result["checks"]["points_per_poll"]["windows"] == 1


def test_cli_reports_the_gates_and_exits_nonzero_for_a_slow_archive(make_session, capsys):
    session = make_session()

    assert archive_hz.main(["--session", str(session), "--hz", "100", "--offset-s", "0",
                            "--poll-s", "10"]) == 0
    printed = capsys.readouterr().out
    assert "rate      : measured 100.0" in printed
    assert "points per poll min 1000" in printed
    assert "verdict   : PASS" in printed

    assert archive_hz.main(["--session", str(session), "--hz", "10", "--offset-s", "0",
                            "--poll-s", "10", "--outdir", str(session / "view10hz")]) == 1
    assert "verdict   : FAIL" in capsys.readouterr().out


def test_10hz_session_is_upsampled_with_an_honest_note(make_session):
    session = make_session()

    result = archive_hz.build(session, hz=100.0, offset_s=0.0, poll_s=10.0)

    assert result["passthrough"] is False
    assert result["grid_s"] == 0.01
    assert result["native_hz"] == pytest.approx(10.0, abs=0.05)
    assert "zero-order hold" in result["note"]
    assert "underlying information stays" in result["note"]
    assert result["rows"] == result["expected_rows"] == 6001


def test_100hz_session_is_passed_through_instead_of_upsampled(make_session):
    session = make_session(buckets=601, step=0.01, bucket_samples=100, archive_hz=100.0)

    result = archive_hz.build(session, hz=100.0, offset_s=0.0, poll_s=10.0)

    assert result["passthrough"] is True
    assert result["grid_s"] is None
    assert result["native_hz"] == pytest.approx(100.0, abs=0.5)
    assert result["rows"] == 601
    assert result["expected_rows"] == 601
    assert result["checks"]["rate"]["measured_hz"] == pytest.approx(100.0, abs=0.5)
    assert result["checks"]["zero_order_hold"]["mismatch"] == 0
    assert "copied as-is" in result["note"]

    _, rows = read_rows(session / "samples-100hz.csv")
    assert len(rows) == 601
    steps = {round(float(b["t_s"]) - float(a["t_s"]), 3) for a, b in zip(rows, rows[1:])}
    assert steps == {0.008, 0.01, 0.012}


def test_100hz_session_downsampled_to_10hz_builds_a_grid(make_session):
    session = make_session(buckets=601, step=0.01, bucket_samples=100, archive_hz=100.0)

    result = archive_hz.build(session, hz=10.0, offset_s=0.0, poll_s=10.0)

    assert result["passthrough"] is False
    assert result["grid_s"] == 0.1
    assert result["checks"]["rate"]["measured_hz"] == pytest.approx(10.0, abs=0.1)
    assert "decimated" in result["note"]

