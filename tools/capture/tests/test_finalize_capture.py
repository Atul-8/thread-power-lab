import csv
from pathlib import Path

import finalize_capture


def read_rows(path):
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_100hz_session_table_keeps_unique_10ms_rows(make_session, tmp_path, monkeypatch):
    monkeypatch.setattr(finalize_capture, "ROOT", tmp_path)
    session = make_session(buckets=51, step=0.01, bucket_samples=100, archive_hz=100.0)
    rows = finalize_capture.read_session(session)
    target = session / "table.csv"

    finalize_capture.write_table(target, rows)

    table = read_rows(target)
    steps = {round(float(b["t_s"]) - float(a["t_s"]), 3) for a, b in zip(table, table[1:])}
    assert steps == {0.01}
    assert len({row["t_s"] for row in table}) == len(table)


def test_10hz_session_table_keeps_the_01s_grid(make_session, tmp_path, monkeypatch):
    monkeypatch.setattr(finalize_capture, "ROOT", tmp_path)
    session = make_session(buckets=21)
    rows = finalize_capture.read_session(session)
    target = session / "table.csv"

    finalize_capture.write_table(target, rows)

    table = read_rows(target)
    assert [row["t_s"] for row in table] == [f"{index * 0.1:.1f}" for index in range(21)]
