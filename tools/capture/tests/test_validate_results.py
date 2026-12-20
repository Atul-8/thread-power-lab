import csv
import json
from pathlib import Path

import pytest

import validate_results


def write_table(path: Path, rows: int = 18000, step: float = 0.1, duplicate_at: int | None = None,
                columns=None) -> Path:
    columns = columns or validate_results.FIELDS
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for index in range(rows):
            t_s = round(index * step, 3)
            seconds = int(t_s)
            stamp = f"01:{seconds // 60:02d}:{seconds % 60:02d}.{int(round((t_s - seconds) * 1000)):03d}"
            if duplicate_at is not None and index == duplicate_at:
                stamp = "01:00:00.000"
            writer.writerow(["2026-12-13", stamp, f"{t_s:.3f}", "4.5", "63.0", "283.5"])
    return path


def test_valid_table_passes(tmp_path):
    path = write_table(tmp_path / "esphome-s2_20261213-0500_samples.csv")
    assert validate_results.validate(path, 18000) == []


def test_too_few_rows_fails(tmp_path):
    path = write_table(tmp_path / "esphome-s2_20261213-0500_samples.csv", rows=100)
    problems = validate_results.validate(path, 18000)
    assert any("rows <" in problem for problem in problems)


def test_non_uniform_step_fails(tmp_path):
    path = write_table(tmp_path / "esphome-s2_20261213-0500_samples.csv", step=0.2)
    problems = validate_results.validate(path, 18000)
    assert any("deviate from a 0.100 s step" in problem for problem in problems)


def test_duplicate_timestamp_fails(tmp_path):
    path = write_table(tmp_path / "esphome-s2_20261213-0500_samples.csv", duplicate_at=5)
    problems = validate_results.validate(path, 18000)
    assert any("not strictly increasing" in problem or "duplicate timestamps" in problem
               for problem in problems)


def test_wrong_columns_fail(tmp_path):
    path = write_table(tmp_path / "esphome-s2_20261213-0500_samples.csv",
                       columns=["time", "t_s", "v_V", "i_mA", "p_mW"])
    problems = validate_results.validate(path, 100)
    assert any("columns" in problem for problem in problems)


def test_bad_file_name_fails(tmp_path):
    path = write_table(tmp_path / "random.csv", rows=10)
    problems = validate_results.validate(path, 10)
    assert any("file name" in problem for problem in problems)


def test_two_csv_per_experiment_is_a_violation(tmp_path, capsys):
    write_table(tmp_path / "matter-s1_20261213-0500_samples.csv", rows=10)
    write_table(tmp_path / "matter-s1_20261213-0600_samples.csv", rows=10)
    code = validate_results.main([str(p) for p in sorted(tmp_path.glob("*.csv"))] + ["--min-rows", "10"])
    out = capsys.readouterr().out
    assert code == 1
    assert "exactly one per experiment" in out

def write_gate_table(path: Path, rows: int = 600, step: float = 0.1, current_mA=63.0,
                     name_hint: str = "") -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(validate_results.FIELDS)
        for index in range(rows):
            t_s = round(index * step, 3)
            seconds = int(t_s)
            stamp = f"01:{seconds // 60:02d}:{seconds % 60:02d}.{int(round((t_s - seconds) * 1000)):03d}"
            current = current_mA(index) if callable(current_mA) else current_mA
            writer.writerow(["2026-12-13", stamp, f"{t_s:.3f}", "5.0", f"{current:.3f}", "0.0"])
    return path


def write_session(root: Path, volts: float = 4.95, rows: int = 40, current_a: float = 0.000500,
                  meta: dict | None = None) -> Path:
    session = root / "20261214-161017-cdf2"
    session.mkdir()
    (session / "meta.json").write_text(json.dumps(meta if meta is not None else {}), encoding="utf-8")
    lines = ["time_s,voltage_v,current_a"]
    for index in range(rows):
        lines.append(f"{index * 0.1:.3f},{volts:.6f},{current_a:.6f}")
    (session / "samples.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return session


def write_supply(session: Path, verdict: str = "PASS", declared: float = 5.0) -> Path:
    path = session / "supply.json"
    path.write_text(json.dumps({"verdict": verdict, "declared_voltage_v": declared,
                                "measured_median_v": 4.95, "entry": "USB 5V"}), encoding="utf-8")
    return path


def test_rate_is_printed_even_without_the_gate(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-s2_20261213-0500_samples.csv", rows=20, current_mA=0.7)
    assert validate_results.main([str(path), "--min-rows", "10"]) == 0
    assert "rate=10.00Hz(t_s)" in capsys.readouterr().out


def test_min_rate_100_fails_on_10hz_table(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-s2_20261213-0500_samples.csv", rows=20, current_mA=0.7)
    code = validate_results.main([str(path), "--min-rows", "10", "--min-rate-hz", "100"])
    out = capsys.readouterr().out
    assert code == 1
    assert "measured 10.00 Hz < --min-rate-hz 100" in out


def test_min_rate_100_passes_on_100hz_table(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-d-mtd160-p1s_20261213-0500_samples.csv",
                            rows=600, step=0.01, current_mA=0.16)
    code = validate_results.main([str(path), "--min-rows", "10", "--min-rate-hz", "100"])
    out = capsys.readouterr().out
    assert code == 0
    assert "rate=100.00Hz" in out


def test_non_uniform_high_rate_grid_fails(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-s2_20261213-0500_samples.csv", rows=300, step=0.01)
    with path.open("a", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerow(["2026-12-13", "01:00:03.500", "3.500", "5.0", "0.7", "0.0"])
    code = validate_results.main([str(path), "--min-rows", "10", "--min-rate-hz", "100"])
    assert code == 1
    assert "break the uniform" in capsys.readouterr().out


def test_sleep_gate_passes_on_the_raw_meta_floor(tmp_path, capsys):
    session = write_session(tmp_path, current_a=0.000158, meta={"totals": {"i_min": 0.0}})
    path = write_gate_table(session / "esphome-e-mtd160-p10s_20261213-0500_samples.csv",
                            rows=50, current_mA=0.158)
    code = validate_results.main([str(path), "--min-rows", "10", "--sleepy"])
    out = capsys.readouterr().out
    assert code == 0
    assert "sleep gate: raw i_min=0.000 mA < 0.050 mA (10 kHz, meta.json) source=sibling meta.json" in out


def test_sleep_gate_fails_on_the_old_2_9ma_cell(tmp_path, capsys):
    session = write_session(tmp_path, meta={"totals": {"i_min": 0.0029}})
    path = write_gate_table(session / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=50)
    code = validate_results.main([str(path), "--min-rows", "10", "--sleepy"])
    out = capsys.readouterr().out
    assert code == 1
    assert "raw i_min=2.900 mA >= 0.050 mA (10 kHz, meta.json)" in out


def test_sleep_gate_cannot_prove_sleep_without_raw_meta(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv",
                            rows=100, current_mA=0.158)
    code = validate_results.main([str(path), "--min-rows", "10", "--sleepy"])
    out = capsys.readouterr().out
    assert code == 1
    assert "cannot prove sleep" in out
    assert "10 kHz raw" in out


def test_sleep_gate_fails_when_meta_lacks_totals_i_min(tmp_path, capsys):
    session = write_session(tmp_path, meta={"totals": {"energy_j": 7.5}})
    path = write_gate_table(session / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=50)
    code = validate_results.main([str(path), "--min-rows", "10", "--sleepy"])
    out = capsys.readouterr().out
    assert code == 1
    assert "carries no totals.i_min" in out
    assert "cannot prove sleep" in out


def test_sleep_gate_fails_when_meta_is_unreadable(tmp_path, capsys):
    session = write_session(tmp_path)
    (session / "meta.json").write_text("{not json", encoding="utf-8")
    path = write_gate_table(session / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=50)
    code = validate_results.main([str(path), "--min-rows", "10", "--sleepy"])
    assert code == 1
    assert "not readable JSON" in capsys.readouterr().out


def test_sleep_gate_uses_an_instantaneous_csv_column(tmp_path):
    path = tmp_path / "raw.csv"
    path.write_text("t_s,v_V,i_instant\n0.0,4.95,0.0\n0.1,4.95,0.7\n0.2,4.95,0.7\n",
                    encoding="utf-8")
    info = validate_results.inspect_table(path)
    problems, note, source = validate_results.sleep_gate(path, info, 0.05)
    assert problems == []
    assert note == "sleep gate: raw i_min=0.000 mA < 0.050 mA (csv instantaneous)"
    assert source is None


def test_sleep_gate_accepts_the_instantaneous_flag(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv",
                            rows=50, current_mA=0.0)
    code = validate_results.main([str(path), "--min-rows", "10", "--sleepy",
                                  "--csv-instantaneous"])
    assert code == 0
    assert "(csv instantaneous)" in capsys.readouterr().out


def test_sleep_gate_reads_the_session_meta_of_a_results_table(tmp_path, capsys):
    session = write_session(tmp_path, meta={"totals": {"i_min": 0.0}})
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv",
                            rows=50, current_mA=0.158)
    path.with_suffix(".json").write_text(json.dumps({"session_dir": str(session)}), encoding="utf-8")
    code = validate_results.main([str(path), "--min-rows", "10", "--sleepy"])
    assert code == 0
    assert "sleep gate: raw i_min=0.000 mA < 0.050 mA (10 kHz, meta.json) source=session_dir=" in capsys.readouterr().out


def test_sleep_gate_is_off_by_default(tmp_path):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv",
                            rows=50, current_mA=3.0)
    assert validate_results.main([str(path), "--min-rows", "10"]) == 0


def test_sleepy_flag_is_an_alias(tmp_path):
    session = write_session(tmp_path, meta={"totals": {"i_min": 0.0029}})
    path = write_gate_table(session / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=50)
    assert validate_results.main([str(path), "--min-rows", "10", "--sleepy"]) == 1
    assert validate_results.SLEEP_I_MIN_MA == 0.05


def test_phase_required_reports_pending_without_metadata(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    code = validate_results.main([str(path), "--min-rows", "10", "--require-phase"])
    out = capsys.readouterr().out
    assert code == 1
    assert "PENDING phase metadata" in out


def test_phase_required_passes_with_a_sidecar(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    path.with_suffix(".json").write_text(json.dumps(
        {"phase": {"mode": "poll-aligned", "poll_s": 10, "offset_s": 0.02}}), encoding="utf-8")
    code = validate_results.main([str(path), "--min-rows", "10", "--require-phase",
                                  "--poll-s", "10"])
    out = capsys.readouterr().out
    assert code == 0
    assert "phase poll-aligned poll_s=10" in out


def test_phase_absent_is_not_fatal_without_the_flag(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    assert validate_results.main([str(path), "--min-rows", "10"]) == 0
    assert "phase PENDING" in capsys.readouterr().out


def test_phase_poll_aligned_needs_offset_s(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    path.with_suffix(".json").write_text(json.dumps(
        {"phase": {"mode": "poll-aligned", "poll_s": 10}}), encoding="utf-8")
    code = validate_results.main([str(path), "--min-rows", "10", "--require-phase"])
    out = capsys.readouterr().out
    assert code == 1
    assert "requires phase.offset_s" in out


def test_phase_poll_s_must_match_the_cli(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    path.with_suffix(".json").write_text(json.dumps(
        {"phase": {"mode": "non-integer-ratio", "poll_s": 1}}), encoding="utf-8")
    code = validate_results.main([str(path), "--min-rows", "10", "--require-phase",
                                  "--poll-s", "10"])
    assert code == 1
    assert "phase.poll_s 1 != --poll-s 10" in capsys.readouterr().out


def test_unknown_phase_mode_fails(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    path.with_suffix(".json").write_text(json.dumps(
        {"phase": {"mode": "whatever", "poll_s": 10}}), encoding="utf-8")
    code = validate_results.main([str(path), "--min-rows", "10", "--require-phase"])
    assert code == 1
    assert "not recognized" in capsys.readouterr().out


def test_supply_gate_fails_when_supply_json_is_missing(tmp_path, capsys):
    session = write_session(tmp_path)
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    code = validate_results.main([str(path), "--min-rows", "10", "--require-supply",
                                  "--session", str(session)])
    out = capsys.readouterr().out
    assert code == 1
    assert "supply.json missing" in out


def test_supply_gate_passes_with_a_pass_supply_json(tmp_path, capsys):
    session = write_session(tmp_path)
    write_supply(session)
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    assert validate_results.main([str(path), "--min-rows", "10", "--require-supply",
                                  "--session", str(session)]) == 0
    assert "CONTRACT OK" in capsys.readouterr().out


def test_supply_gate_fails_on_a_failing_supply_json(tmp_path, capsys):
    session = write_session(tmp_path)
    write_supply(session, verdict="FAIL")
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    code = validate_results.main([str(path), "--min-rows", "10", "--require-supply",
                                  "--session", str(session)])
    assert code == 1
    assert "verdict 'FAIL' != PASS" in capsys.readouterr().out


def test_supply_gate_flags_a_stale_supply_json(tmp_path, capsys):
    session = write_session(tmp_path)
    write_supply(session, declared=3.8)
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    code = validate_results.main([str(path), "--min-rows", "10", "--require-supply",
                                  "--session", str(session)])
    assert code == 1
    assert "stale" in capsys.readouterr().out


def test_check_session_flags_a_legacy_session_as_pending(tmp_path, capsys):
    session = write_session(tmp_path)
    write_supply(session)
    code = validate_results.main(["--check-session", str(session), "--require-phase",
                                  "--require-supply"])
    out = capsys.readouterr().out
    assert code == 1
    assert "PENDING" in out
    assert "SESSION OK" not in out


def test_check_session_ok_line_lists_only_the_requested_gates(tmp_path, capsys):
    session = write_session(tmp_path, current_a=0.000158, meta={"totals": {"i_min": 0.0}})
    write_supply(session)
    code = validate_results.main(["--check-session", str(session), "--sleepy"])
    out = capsys.readouterr().out
    assert code == 0
    assert "SESSION OK: requested gates passed (archive, supply, sleep); phase not requested (PENDING)" in out


def test_check_session_ok_line_does_not_claim_supply_when_it_is_missing(tmp_path, capsys):
    session = write_session(tmp_path)
    code = validate_results.main(["--check-session", str(session)])
    out = capsys.readouterr().out
    assert code == 0
    assert "requested gates passed (archive)" in out
    assert "supply not verified (no supply.json)" in out
    assert "phase not requested (PENDING)" in out


def test_check_session_passes_once_phase_and_supply_are_recorded(tmp_path, capsys):
    session = write_session(tmp_path)
    write_supply(session)
    (session / "meta.json").write_text(json.dumps(
        {"phase": {"mode": "poll-aligned", "poll_s": 10, "offset_s": 0.0}}), encoding="utf-8")
    code = validate_results.main(["--check-session", str(session), "--require-phase",
                                  "--require-supply"])
    out = capsys.readouterr().out
    assert code == 0
    assert "phase     : poll-aligned" in out
    assert "SESSION OK: requested gates passed (archive, supply, phase)" in out


def test_check_session_sleep_gate_uses_the_raw_meta_floor(tmp_path, capsys):
    session = write_session(tmp_path, current_a=0.000158,
                            meta={"totals": {"i_min": 0.0},
                                  "phase": {"mode": "non-integer-ratio", "poll_s": 10}})
    write_supply(session)
    code = validate_results.main(["--check-session", str(session), "--sleepy"])
    out = capsys.readouterr().out
    assert code == 0
    assert "sleep gate: raw i_min=0.000 mA < 0.050 mA (10 kHz, meta.json) source=sibling meta.json" in out


def test_check_session_sleep_gate_rejects_a_non_sleeping_session(tmp_path, capsys):
    session = write_session(tmp_path, meta={"totals": {"i_min": 0.0029}})
    write_supply(session)
    code = validate_results.main(["--check-session", str(session), "--sleepy"])
    out = capsys.readouterr().out
    assert code == 1
    assert "raw i_min=2.900 mA >= 0.050 mA (10 kHz, meta.json)" in out


def test_phase_sidecar_with_a_utf8_bom_is_still_read(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    path.with_suffix(".json").write_text(
        '{"phase": {"mode": "poll-aligned", "poll_s": 10, "offset_s": 0.0}}',
        encoding="utf-8-sig")
    code = validate_results.main([str(path), "--min-rows", "10", "--require-phase"])
    assert code == 0
    assert "phase poll-aligned" in capsys.readouterr().out


def test_unreadable_metadata_is_reported(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    path.with_suffix(".json").write_text("{not json", encoding="utf-8")
    code = validate_results.main([str(path), "--min-rows", "10", "--require-phase"])
    out = capsys.readouterr().out
    assert code == 1
    assert "unreadable metadata" in out
    assert "PENDING phase metadata" in out

def test_supply_status_is_reported_when_the_session_is_locatable(tmp_path, capsys):
    session = write_session(tmp_path)
    write_supply(session)
    path = write_gate_table(session / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    assert validate_results.main([str(path), "--min-rows", "10"]) == 0
    assert "supply PASS declared=5.0 V" in capsys.readouterr().out


def test_supply_status_reports_a_missing_file_without_failing_by_default(tmp_path, capsys):
    session = write_session(tmp_path)
    path = write_gate_table(session / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    assert validate_results.main([str(path), "--min-rows", "10"]) == 0
    out = capsys.readouterr().out
    assert "supply.json missing (live check" in out

def test_max_idle_flag_keeps_working_with_the_raw_gate(tmp_path, capsys):
    session = write_session(tmp_path, meta={"totals": {"i_min": 0.0}})
    path = write_gate_table(session / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=50)
    code = validate_results.main([str(path), "--min-rows", "10", "--max-idle-min-ma", "0.05"])
    assert code == 0
    assert "(10 kHz, meta.json)" in capsys.readouterr().out


def write_anchor_sidecar(path: Path, mode: str = "local-clock", offset=None) -> Path:
    sidecar = path.with_name(f"{path.stem}.anchor.json")
    sidecar.write_text(json.dumps(
        {"anchor": {"mode": mode, "ntp_offset_s": offset,
                    "note": "仪表本地钟，未做 NTP 校正"}}), encoding="utf-8")
    return sidecar


def test_local_clock_anchor_fails_without_the_switch(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    write_anchor_sidecar(path)

    code = validate_results.main([str(path), "--min-rows", "10"])

    out = capsys.readouterr().out
    assert code == 1
    assert "clock anchor local-clock" in out
    assert "NOT network time" in out
    assert "--allow-local-clock" in out
    assert "仪表本地钟，未做 NTP 校正" in out


def test_local_clock_anchor_passes_with_the_switch(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    write_anchor_sidecar(path)

    code = validate_results.main([str(path), "--min-rows", "10", "--allow-local-clock"])

    out = capsys.readouterr().out
    assert code == 0
    assert "clock anchor local-clock" in out
    assert "accepted by --allow-local-clock" in out
    assert "instrument local clock (accepted by --allow-local-clock)" in out


def test_ntp_anchor_passes_without_the_switch(tmp_path, capsys):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    write_anchor_sidecar(path, "ntp", -2.5)

    code = validate_results.main([str(path), "--min-rows", "10"])

    out = capsys.readouterr().out
    assert code == 0
    assert "clock anchor ntp offset -2.5" in out
    assert "network timestamps" in out


def test_validate_api_gates_the_local_clock(tmp_path):
    path = write_gate_table(tmp_path / "esphome-e-mtd160-p10s_20261213-0500_samples.csv", rows=20)
    write_anchor_sidecar(path)

    problems = validate_results.validate(path, 10)
    assert any("local clock" in problem for problem in problems)
    assert validate_results.validate(path, 10, allow_local_clock=True) == []

