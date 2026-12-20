import json

import phase
import pytest
import validate_results


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_default_records_multi_poll_average_with_null_offset(make_session):
    session = make_session()
    block = phase.write_phase(session, poll_s=10.0)

    assert block["mode"] == "multi-poll-average"
    assert block["poll_s"] == 10.0
    assert block["offset_s"] is None
    assert block["polls_in_window"] == 180
    assert "180 polls of 10 s" in block["note"]

    meta = read(session / "meta.json")
    assert meta["phase"] == block
    assert meta["totals"]["i_min"] == 0.0
    mirror = read(session / "experiment.json")
    assert mirror["phase"] == block
    assert mirror["window"]["measurement_s"] == 1800.0
    assert validate_results.phase_checks(meta["phase"]) == []


def test_write_is_idempotent(make_session):
    session = make_session()
    phase.write_phase(session, poll_s=10.0)
    first_meta = (session / "meta.json").read_bytes()
    first_experiment = (session / "experiment.json").read_bytes()

    phase.write_phase(session, poll_s=10.0)

    assert (session / "meta.json").read_bytes() == first_meta
    assert (session / "experiment.json").read_bytes() == first_experiment


def test_poll_period_falls_back_to_the_experiment_variant(make_session):
    session = make_session(variant="th2")
    block = phase.write_phase(session)

    # 契约现状：th2 poll = 120 s（与 120 s 上报同拍）→ 1800 s 窗口 15 个 poll
    assert block["poll_s"] == 120.0
    assert "variants.th2.poll_ms" in block["note"]
    assert block["polls_in_window"] == 15


def test_cli_poll_period_wins_over_the_contract(make_session):
    session = make_session(variant="th4")
    block = phase.write_phase(session, poll_s=30.0)

    assert block["poll_s"] == 30.0
    assert "cli --poll-s" in block["note"]
    assert block["polls_in_window"] == 60


def test_variant_without_poll_ms_needs_an_explicit_poll_period(make_session):
    session = make_session(variant="th6", name="th6-sleep-only")

    with pytest.raises(phase.PhaseError) as excinfo:
        phase.write_phase(session)

    assert "--poll-s" in str(excinfo.value)
    assert "phase" not in read(session / "meta.json")


def test_phase_offset_switches_to_poll_aligned(make_session):
    session = make_session()
    block = phase.write_phase(session, poll_s=10.0, phase_offset=0.35)

    assert block["mode"] == "poll-aligned"
    assert block["offset_s"] == 0.35
    assert validate_results.phase_checks(block) == []


def test_validator_still_rejects_an_unknown_mode():
    problems = validate_results.phase_checks({"mode": "wishful", "poll_s": 10.0})

    assert problems and "not recognized" in problems[0]


def test_dry_run_writes_nothing(make_session):
    session = make_session()
    before = (session / "meta.json").read_bytes()

    block = phase.write_phase(session, poll_s=10.0, dry_run=True)

    assert block["mode"] == "multi-poll-average"
    assert (session / "meta.json").read_bytes() == before


def test_cli_writes_the_block(make_session, capsys):
    session = make_session()

    assert phase.main(["--session", str(session), "--poll-s", "10"]) == 0

    printed = capsys.readouterr().out
    assert "multi-poll-average" in printed
    assert read(session / "meta.json")["phase"]["polls_in_window"] == 180


def test_cli_reports_a_missing_poll_period(make_session, capsys):
    session = make_session(variant="th6", name="th6-sleep-only")

    assert phase.main(["--session", str(session)]) == 2

    assert "FAIL phase" in capsys.readouterr().err
