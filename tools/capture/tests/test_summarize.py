import csv

import pytest

import summarize


def write_table(path, currents, volts=None):
    volts = volts or [4.5] * len(currents)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "clock", "t_s", "v_V", "i_mA", "p_mW"])
        for index, current in enumerate(currents):
            writer.writerow(["2026-12-13", f"01:00:{index:02d}.000", f"{index * 0.1:.1f}",
                             f"{volts[index]}", f"{current}", f"{volts[index] * current:.3f}"])
    return path


def test_summarise_reports_energy_and_duty(tmp_path):
    path = write_table(tmp_path / "cell_20261213-0100_samples.csv",
                       [60.0] * 90 + [75.0] * 10)
    info = summarize.summarise(path)
    assert info["rows"] == 100
    assert info["exp"] == "cell"
    assert info["avg_mA"] == pytest.approx(61.5, abs=0.001)
    assert info["min_mA"] == 60.0 and info["max_mA"] == 75.0
    assert info["e_report_uAh"] == pytest.approx(61.5 * 120 / 3600 * 1000, abs=0.2)
    assert info["days_1600mah"] == pytest.approx(1600 / 61.5 / 24, abs=0.01)
    assert info["active_share_pct"] == pytest.approx(10.0, abs=0.1)
    assert info["idle_share_pct"] == pytest.approx(90.0, abs=0.1)


def test_summarise_span_uses_t_s(tmp_path):
    path = write_table(tmp_path / "cell_20261213-0100_samples.csv", [50.0, 50.0, 50.0])
    info = summarize.summarise(path)
    assert info["span_s"] == pytest.approx(0.2, abs=0.001)


def test_matrix_row_contains_all_columns(tmp_path):
    path = write_table(tmp_path / "matter-s1_20261213-0100_samples.csv", [40.0, 40.0])
    info = summarize.summarise(path)
    row = summarize.matrix_row(info, "matter", "s1", "OK", "note")
    assert row.startswith("| matter-s1 | matter | s1 | OK | 40.000 |")
    assert row.endswith("| note |")


def test_empty_table_raises(tmp_path):
    path = tmp_path / "empty_20261213-0100_samples.csv"
    path.write_text("date,clock,t_s,v_V,i_mA,p_mW\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="empty table"):
        summarize.summarise(path)
