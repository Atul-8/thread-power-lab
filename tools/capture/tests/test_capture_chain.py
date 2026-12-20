import json
import os
import subprocess

import capture_chain


def test_newest_session_picks_latest(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    old = sessions / "20261214-100000-aaaa"
    new = sessions / "20261214-110000-bbbb"
    old.mkdir()
    new.mkdir()
    os.utime(old, (1000, 1000))
    os.utime(new, (2000, 2000))
    assert capture_chain.newest_session(tmp_path) == new


def test_newest_session_without_directory(tmp_path):
    assert capture_chain.newest_session(tmp_path) is None


def test_round_is_refused_when_supply_gate_fails(tmp_path, monkeypatch):
    outdir = tmp_path / "out"
    (outdir / "sessions" / "20261214-110000-bbbb").mkdir(parents=True)
    log = tmp_path / "capture.log"

    class Done:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: Done())
    monkeypatch.setattr(capture_chain, "run_phase", lambda session, poll_s, offset, log: 0)
    monkeypatch.setattr(capture_chain, "run_supply_gate", lambda session, log: 1)
    assert capture_chain.run_round("th2", 1, 60.0, 1800.0, "", "iotpower_cc", outdir, log) == 1


def test_round_passes_when_supply_gate_passes(tmp_path, monkeypatch):
    outdir = tmp_path / "out"
    (outdir / "sessions" / "20261214-110000-bbbb").mkdir(parents=True)
    log = tmp_path / "capture.log"

    class Done:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: Done())
    monkeypatch.setattr(capture_chain, "run_phase", lambda session, poll_s, offset, log: 0)
    monkeypatch.setattr(capture_chain, "run_supply_gate", lambda session, log: 0)
    assert capture_chain.run_round("th2", 1, 60.0, 1800.0, "", "iotpower_cc", outdir, log) == 0


def test_round_is_refused_when_phase_metadata_fails(tmp_path, monkeypatch):
    outdir = tmp_path / "out"
    (outdir / "sessions" / "20261214-110000-bbbb").mkdir(parents=True)
    log = tmp_path / "capture.log"
    seen = []

    class Done:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: Done())
    monkeypatch.setattr(capture_chain, "run_phase", lambda session, poll_s, offset, log: 2)
    monkeypatch.setattr(capture_chain, "run_supply_gate",
                        lambda session, log: seen.append(session) or 0)

    assert capture_chain.run_round("th6", 1, 60.0, 1800.0, "", "iotpower_cc", outdir, log) == 4
    assert seen == []


def test_phase_runs_before_the_supply_gate(tmp_path, monkeypatch):
    outdir = tmp_path / "out"
    (outdir / "sessions" / "20261214-110000-bbbb").mkdir(parents=True)
    log = tmp_path / "capture.log"
    order = []

    class Done:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: Done())
    monkeypatch.setattr(capture_chain, "run_phase",
                        lambda session, poll_s, offset, log: order.append("phase") or 0)
    monkeypatch.setattr(capture_chain, "run_supply_gate",
                        lambda session, log: order.append("supply") or 0)

    assert capture_chain.run_round("th2", 1, 60.0, 1800.0, "", "iotpower_cc", outdir, log,
                                   10.0, None) == 0
    assert order == ["phase", "supply"]


def test_run_phase_writes_the_block_before_the_supply_gate(make_session, tmp_path):
    session = make_session()
    log = tmp_path / "capture.log"

    assert capture_chain.run_phase(session, 10.0, None, log) == 0

    meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
    assert meta["phase"]["mode"] == "multi-poll-average"
    assert meta["phase"]["polls_in_window"] == 180
    assert "phase" in log.read_text(encoding="utf-8")


def test_run_phase_passes_the_operator_offset(make_session, tmp_path):
    session = make_session()

    assert capture_chain.run_phase(session, 10.0, 0.25, tmp_path / "capture.log") == 0

    meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
    assert meta["phase"]["mode"] == "poll-aligned"
    assert meta["phase"]["offset_s"] == 0.25


def test_run_phase_refuses_a_session_without_a_poll_period(make_session, tmp_path, capsys):
    session = make_session(variant="th6", name="th6-sleep-only")

    assert capture_chain.run_phase(session, None, None, tmp_path / "capture.log") == 2

    meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
    assert "phase" not in meta
    assert "FAIL phase" in capsys.readouterr().out


def test_run_round_passes_the_archive_rate(tmp_path, monkeypatch):
    outdir = tmp_path / "out"
    (outdir / "sessions" / "20261214-110000-bbbb").mkdir(parents=True)
    log = tmp_path / "capture.log"
    commands = []

    class Done:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(command, **kwargs):
        commands.append(command)
        return Done()

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(capture_chain, "run_phase", lambda session, poll_s, offset, log: 0)
    monkeypatch.setattr(capture_chain, "run_supply_gate", lambda session, log: 0)

    assert capture_chain.run_round("th2", 1, 60.0, 1800.0, "", "iotpower_cc", outdir, log,
                                   10.0, None) == 0
    assert "--archive-hz" in commands[0]
    assert commands[0][commands[0].index("--archive-hz") + 1] == "100"

    assert capture_chain.run_round("th2", 1, 60.0, 1800.0, "", "iotpower_cc", outdir, log,
                                   10.0, None, 10.0) == 0
    assert commands[1][commands[1].index("--archive-hz") + 1] == "10"


def test_main_defaults_to_a_100hz_archive(tmp_path, monkeypatch):
    seen = {}

    def fake_round(exp, index, warmup, window, notes, meter, outdir, log, poll_s,
                   phase_offset, archive_hz=100.0):
        seen["archive_hz"] = archive_hz
        return 0

    monkeypatch.setattr(capture_chain, "run_round", fake_round)

    assert capture_chain.main(["--exp", "th2", "--log", str(tmp_path / "capture.log")]) == 0
    assert seen["archive_hz"] == 100.0

