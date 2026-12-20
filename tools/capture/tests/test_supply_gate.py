import csv

import supply_gate

CONTRACT = """schema: 2
supply:
  voltage_v: 5.0
  entry: "USB 5V (IoT Power CC pass-through)"
  usb_connected: true
"""

CONTRACT_WITHOUT_SUPPLY = "schema: 2\n"


def write_session(root, volts, name="20261214-120000-abcd", header=("time_s", "voltage_v", "current_a")):
    session = root / name
    session.mkdir()
    with (session / "samples.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for index, value in enumerate(volts):
            writer.writerow([f"{index * 0.1:.1f}", f"{value:.6f}", "0.001"])
    return session


def write_contract(root, text=CONTRACT):
    path = root / "experiment.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_pass_within_tolerance_and_writes_metadata(tmp_path):
    contract = write_contract(tmp_path)
    session = write_session(tmp_path, [4.95] * 40 + [4.40] * 5)
    assert supply_gate.main(["--session", str(session), "--contract", str(contract)]) == 0
    payload = (session / "supply.json").read_text(encoding="utf-8")
    assert '"verdict": "PASS"' in payload
    assert '"entry": "USB 5V (IoT Power CC pass-through)"' in payload


def test_fail_when_battery_caliber_declared(tmp_path):
    contract = write_contract(tmp_path)
    session = write_session(tmp_path, [3.80] * 30)
    assert supply_gate.main(["--session", str(session), "--contract", str(contract)]) == 1


def test_tolerance_boundary(tmp_path):
    contract = write_contract(tmp_path)
    inside = write_session(tmp_path, [4.80] * 20, name="inside")
    outside = write_session(tmp_path, [4.79] * 20, name="outside")
    assert supply_gate.main(["--session", str(inside), "--contract", str(contract), "--no-write"]) == 0
    assert supply_gate.main(["--session", str(outside), "--contract", str(contract), "--no-write"]) == 1


def test_fail_without_supply_block(tmp_path):
    contract = write_contract(tmp_path, CONTRACT_WITHOUT_SUPPLY)
    session = write_session(tmp_path, [4.95] * 10)
    assert supply_gate.main(["--session", str(session), "--contract", str(contract)]) == 2


def test_fail_without_voltage_column(tmp_path):
    contract = write_contract(tmp_path)
    session = write_session(tmp_path, [0.0] * 10, header=("time_s", "current_a", "power_mw"))
    assert supply_gate.main(["--session", str(session), "--contract", str(contract)]) == 2


def test_reads_archive_v_avg_column(tmp_path):
    contract = write_contract(tmp_path)
    session = tmp_path / "20261214-120000-abcd"
    session.mkdir()
    path = session / "samples-20261214.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time", "elapsed_s", "v_avg", "i_avg"])
        for index in range(10):
            writer.writerow(["2026-12-14 01:00:00.000", f"{index * 0.1:.3f}", "4.93", "0.001"])
    assert supply_gate.main(["--session", str(session), "--contract", str(contract)]) == 0


def test_evaluate_reports_deviation_sign(tmp_path):
    result = supply_gate.evaluate([4.9] * 3, 5.0, entry="USB", usb_connected=True)
    assert result["verdict"] == "PASS"
    assert result["deviation_v"] == -0.1
    assert round(result["measured_median_v"], 3) == 4.9
