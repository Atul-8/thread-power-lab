import csv
import json

import pytest

import poll_profile

FLOOR = 0.16
WAKE = 0.60
REPORT = 30.0


def write_fixture(path, hz=100.0, seconds=60.0, poll_s=10.0, wake_s=0.1, wake=WAKE,
                  floor=FLOOR, report=None, report_every=120.0, report_len=0.5,
                  style="results"):
    dt = 1.0 / hz
    rows = int(round(seconds * hz)) + 1
    wake_steps = max(1, int(round(wake_s * hz)))
    poll_steps = int(round(poll_s * hz))
    report_steps = int(round(report_len * hz))
    report_poll = int(round(report_every * hz))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if style == "results":
            writer.writerow(["date", "clock", "t_s", "v_V", "i_mA", "p_mW"])
        else:
            writer.writerow(["time_s", "voltage_v", "current_a"])
        for index in range(rows):
            value = floor
            if report is not None and index % report_poll < report_steps:
                value = report
            elif index % poll_steps < wake_steps:
                value = wake
            t_s = round(index * dt, 3)
            whole = int(t_s)
            clock = f"01:{whole // 60:02d}:{whole % 60:02d}.{int(round((t_s - whole) * 1000)):03d}"
            if style == "results":
                writer.writerow(["2026-12-13", clock, f"{t_s:.3f}", "4.95",
                                 f"{value:.3f}", f"{value * 4.95:.3f}"])
            else:
                writer.writerow([f"{t_s:.3f}", "4.950000", f"{value / 1000.0:.9f}"])
    return path


def run_json(path, *extra):
    import io
    import contextlib

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = poll_profile.main([str(path), "--json", *extra])
    return code, json.loads(buffer.getvalue())


def test_reports_the_four_parameters_and_event_count(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", seconds=60.0, report=REPORT, report_every=120.0)
    code, payload = run_json(path, "--poll-s", "10")
    profile = payload["profiles"][0]
    assert code == 0
    assert profile["i_min_mA"] == pytest.approx(FLOOR, abs=0.001)
    assert profile["floor_mA"] == pytest.approx(FLOOR, abs=0.001)
    assert profile["wake_duration_ms"]["median"] == pytest.approx(100.0, abs=15.0)
    assert profile["wake_peak_mA"] == pytest.approx(WAKE, abs=0.001)
    assert profile["event_count"] == 1
    assert profile["energy_per_poll"]["uAh"] > 0
    assert profile["self_check"]["pass"] is True


def test_output_prints_baseline_wake_peak_per_poll_and_events(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", seconds=60.0, report=REPORT, report_every=120.0)
    assert poll_profile.main([str(path), "--poll-s", "10"]) == 0
    out = capsys.readouterr().out
    assert "baseline    : I_min 0.160 mA" in out
    assert "100.0 ms" in out
    assert "peak 0.600 mA" in out
    assert "per poll    :" in out and "baseline 0." in out and "wake 0." in out
    assert "events(120s): 1 events" in out


def test_self_check_deviation_is_printed_and_within_tolerance(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", seconds=60.0, report=REPORT, report_every=120.0)
    assert poll_profile.main([str(path), "--poll-s", "10"]) == 0
    out = capsys.readouterr().out
    assert "self-check  : baseline + wake vs whole-window average" in out
    assert "(<= 5 % PASS)" in out


def test_per_poll_energy_is_monotonic_in_poll_s(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", seconds=240.0)
    code = poll_profile.main([str(path), "--poll-s", "1", "10", "60"])
    out = capsys.readouterr().out
    assert code == 0
    assert "monotonic   : PASS" in out
    energies = [line.split()[1] for line in out.splitlines() if line.strip().startswith(("1 ", "10 ", "60 "))]
    values = [float(value) for value in energies]
    assert values == sorted(values) and len(set(values)) == 3


def test_ten_hz_archive_warns_and_marks_bounds(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", hz=10.0, seconds=60.0)
    assert poll_profile.main([str(path), "--poll-s", "10"]) == 0
    out = capsys.readouterr().out
    assert "need >=100 Hz archive or the raw 10 kHz stream" in out
    assert "sampling-limited lower bound" in out


def test_events_are_excluded_from_the_sleep_overhead(tmp_path):
    with_events = write_fixture(tmp_path / "with.csv", seconds=200.0, report=REPORT, report_every=120.0)
    without = write_fixture(tmp_path / "without.csv", seconds=200.0, report=None)
    _, payload = run_json(with_events, "--poll-s", "10")
    _, baseline = run_json(without, "--poll-s", "10")
    with_profile = payload["profiles"][0]
    base_profile = baseline["profiles"][0]
    assert with_profile["event_count"] == 2
    assert with_profile["wake_peak_mA"] == pytest.approx(WAKE, abs=0.001)
    assert with_profile["energy_event_mJ"] > 0.0
    with_poll = with_profile["energy_per_poll"]["uAh"]
    base_poll = base_profile["energy_per_poll"]["uAh"]
    assert abs(with_poll - base_poll) / base_poll < 0.01


def test_deep_sleep_session_has_no_wakes(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", wake=FLOOR, report=None)
    assert poll_profile.main([str(path), "--poll-s", "1", "10"]) == 0
    out = capsys.readouterr().out
    assert "0 wakes (no sample above baseline" in out
    assert "events(120s): 0 events" in out
    assert "monotonic   : PASS" in out


def test_resolution_warning_is_not_fatal_but_points_at_the_fix(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", hz=10.0, seconds=60.0)
    assert poll_profile.main([str(path), "--poll-s", "1"]) == 0
    out = capsys.readouterr().out
    assert "12 samples per 1 s poll < 100" not in out
    assert "10 samples per 1 s poll < 100" in out


def test_session_style_columns_are_autodetected(tmp_path):
    path = write_fixture(tmp_path / "samples.csv", hz=10.0, seconds=60.0, style="session")
    _, payload = run_json(path, "--poll-s", "10")
    profile = payload["profiles"][0]
    assert profile["rate_hz"] == pytest.approx(10.0, abs=0.01)
    assert profile["i_min_mA"] == pytest.approx(FLOOR, abs=0.001)


def test_missing_voltage_column_is_an_error(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("t_s,i_mA\n0.0,0.16\n0.1,0.16\n0.2,0.16\n", encoding="utf-8")
    with pytest.raises(SystemExit) as excinfo:
        poll_profile.main([str(path)])
    assert "voltage" in str(excinfo.value)


def test_single_poll_has_no_monotonic_section(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", seconds=60.0)
    assert poll_profile.main([str(path), "--poll-s", "10"]) == 0
    assert "monotonic" not in capsys.readouterr().out


def test_non_monotonic_reasons_name_sampling_and_lock_in():
    reasons = poll_profile.monotonic_reasons([1.0, 10.0], 10.0, 10.0, False)
    joined = " | ".join(reasons)
    assert "sampling 10.00 Hz < 100 Hz" in joined
    assert "lock-in" in joined
    assert "not monotonic" in joined


def test_json_output_has_every_required_field(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", seconds=60.0)
    code, payload = run_json(path, "--poll-s", "10")
    profile = payload["profiles"][0]
    for key in ("i_min_mA", "floor_mA", "wake_duration_ms", "wake_peak_mA",
                "energy_per_poll", "event_count", "self_check", "resolution"):
        assert key in profile
    assert code == 0

def test_bursts_off_the_report_period_are_not_events(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", seconds=60.0, report=REPORT, report_every=30.0)
    assert poll_profile.main([str(path), "--poll-s", "10"]) == 0
    out = capsys.readouterr().out
    assert "events(120s): 0 events" in out
    assert "NOT classified as report events" in out
    assert "kept as wake" in out


def test_single_burst_is_an_event_with_an_unverified_period(tmp_path, capsys):
    path = write_fixture(tmp_path / "cell.csv", seconds=60.0, report=REPORT, report_every=120.0)
    assert poll_profile.main([str(path), "--poll-s", "10"]) == 0
    out = capsys.readouterr().out
    assert "events(120s): 1 events" in out
    assert "report period is not verifiable" in out
