#!/usr/bin/env python3
"""Flash each of the 7 delivery experiments and capture it as 15x120 s chunks (with retries)."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRATCH = ROOT.parent / "_scratch"
DELIVERY = ROOT / "results"
LOG = ROOT / ".tmp" / "delivery_all.log"

ESP_OFFSETS = (("0x2000", "bootloader/bootloader.bin"), ("0x8000", "partition_table/partition-table.bin"),
               ("0x9000", "ota_data_initial.bin"), ("0x10000", "app.bin"))
MAT_OFFSETS = (("0x2000", "bootloader/bootloader.bin"), ("0xc000", "partition_table/partition-table.bin"),
               ("0x1d000", "ota_data_initial.bin"), ("0x20000", "sensors.bin"))

EXPERIMENTS = [
    ("esphome-online", "esphome", SCRATCH / "esphome-d"),
    ("matter-online", "matter", ROOT / "experiments/matter-s2-sleep/build61"),
    ("esphome-ds-160", "esphome", SCRATCH / "esphome-ds"),
    ("esphome-ds-80", "esphome", SCRATCH / "esphome-ds80"),
    ("matter-ds-160", "matter", ROOT / "experiments/matter-s2-sleep/build61ds"),
    ("matter-ds-80", "matter", ROOT / "experiments/matter-s3-sleep/build61ds"),
    ("pure-sleep", "esphome", SCRATCH / "esphome-pure"),
]


def log(message: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {message}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def silent(cmd: list[str], cwd: Path | None = None) -> int:
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def flash(kind: str, directory: Path) -> bool:
    offsets = ESP_OFFSETS if kind == "esphome" else MAT_OFFSETS
    silent([sys.executable, str(ROOT / "tools/s3-reset/serial_cmd.py"), "--port", "COM34", "dl", "1500"])
    time.sleep(3)
    cmd = [sys.executable, "-m", "esptool", "-p", "COM56", "-b", "460800", "--before", "no-reset",
           "--after", "hard-reset", "write-flash", "--flash-mode", "dio", "--flash-freq", "80m",
           "--flash-size", "4MB"]
    for offset, rel in offsets:
        cmd += [offset, str(directory / rel)]
    code = silent(cmd)
    log(f"    flash rc={code}")
    if code != 0:
        return False
    silent([sys.executable, str(ROOT / "tools/s3-reset/serial_cmd.py"), "--port", "COM34", "rel", "1"])
    silent([sys.executable, str(ROOT / "tools/s3-reset/serial_cmd.py"), "--port", "COM34", "reset"])
    time.sleep(10)
    return True


def commission() -> None:
    sys.path.insert(0, str(ROOT / "tools/ha"))
    import asyncio

    import ha_login  # noqa: PLC0415

    async def go() -> bool:
        token = ha_login.token()
        reply = (await ha_login._ws(token, [{"type": "matter/commission_on_network",
                                              "pin": 20202021}]))[0]
        return bool(reply.get("success"))

    try:
        ok = asyncio.run(go())
    except Exception as exc:  # noqa: BLE001
        log(f"    commission error: {exc}")
        ok = False
    log(f"    commission -> {ok}")


def main() -> int:
    for name, kind, directory in EXPERIMENTS:
        done = DELIVERY / "csv" / f"{name}.csv"
        if done.is_file() and done.stat().st_size > 1000:
            log(f"=== {name}: already captured, skipping ===")
            continue
        log(f"=== {name} ({kind}) ===")
        if not flash(kind, directory):
            log(f"    flash failed for {name}")
            continue
        if kind == "matter":
            commission()
        log(f"    chunked capture 15x120 s")
        code = silent([sys.executable, str(ROOT / "tools/bench/chunk_capture.py"),
                       "--exp", name, "--chunk", "120", "--chunks", "15", "--retries", "3"])
        log(f"    chunk capture rc={code} (resumable; next start continues this cell)")
    log("all experiments processed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
