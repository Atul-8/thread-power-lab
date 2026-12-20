#!/usr/bin/env python3
"""Serial gateway collector: read the C6 Thread gateway's console and log datagrams.

The gateway runs ESP-IDF `ot_cli` with a USB-Serial/JTAG console. When a Thread
peer sends UDP to the gateway's bound port, the console prints one line per
datagram:

    <n> bytes from <ipv6> <port> <payload>

This tool tails that console, parses those lines, and appends rows to
results/<exp>.csv (same column family as tools/collector.py so analyze.py can
consume it).

Usage:
    serial_gateway.py init   --port COM39
    serial_gateway.py listen --port COM39 --exp th0-always-on --seconds 1800
    serial_gateway.py self-test
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

RECV_RE = re.compile(r"^(?P<n>\d+) bytes from (?P<addr>\S+) (?P<port>\d+)\s(?P<payload>.*)$")
FIELDS = ["received_at", "exp", "seq", "temp", "hum", "press", "src", "raw"]

INIT_SEQUENCE = [
    "ot ifconfig up",
    "ot thread start",
    "ot udp open",
    "ot udp bind :: 5005",
]


def records_from_lines(lines):
    """Yield records, merging continuation lines of a multi-record datagram.

    The gateway console prints a whole datagram on one line; when the payload
    itself contains newlines (th5 batches two JSON reports per datagram) the
    following lines belong to the same datagram and start with '{'.
    """
    pending = None
    for line in lines:
        record = parse_datagram(line)
        if record is not None:
            if pending is not None:
                yield pending
            pending = record
            continue
        stripped = line.strip()
        if pending is not None and stripped.startswith("{"):
            pending["raw"] += "\n" + stripped
            _merge_json(pending, stripped)
            continue
        if pending is not None:
            yield pending
            pending = None
    if pending is not None:
        yield pending


def _merge_json(record: dict, chunk: str) -> None:
    try:
        data = json.loads(chunk)
    except json.JSONDecodeError:
        return
    for key in ("exp", "seq", "temp", "hum", "press"):
        if key in data:
            record[key] = data[key]


def parse_datagram(line: str) -> dict | None:
    """Parse one console line into a record, or None when it is not a datagram."""
    match = RECV_RE.match(line.strip())
    if not match:
        return None
    payload = match.group("payload")
    record = {
        "src": f"{match.group('addr')}:{match.group('port')}",
        "raw": payload,
        "expected_bytes": int(match.group("n")),
        "exp": "",
        "seq": "",
        "temp": "",
        "hum": "",
        "press": "",
    }
    for chunk in payload.split("\n"):
        chunk = chunk.strip()
        if not chunk.startswith("{"):
            continue
        try:
            data = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        record["exp"] = data.get("exp", "")
        record["seq"] = data.get("seq", "")
        record["temp"] = data.get("temp", "")
        record["hum"] = data.get("hum", "")
        record["press"] = data.get("press", "")
    return record


def append_csv(path: Path, record: dict, exp: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    row = {key: record.get(key, "") for key in FIELDS}
    row["received_at"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    row["exp"] = row["exp"] or exp
    with path.open("a", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def self_test() -> int:
    single = (
        "8 bytes from fdeb:898f:1abd:ba90:fbc:8813:6dba:938d 5005 "
        '{"exp":"th0-always-on","seq":3,"temp":24.12,"hum":45.3,"press":1009.2}'
    )
    batch_head = (
        '60 bytes from fd00::1 5005 {"exp":"th5-max-optimized","seq":1,"temp":1}'
    )
    batch_tail = '{"exp":"th5-max-optimized","seq":2,"temp":2}'
    noise = ["I (1234) OPENTHREAD: something", "Done", "esp32c6> "]

    failures = 0

    def check(name, ok, detail=""):
        nonlocal failures
        print(("PASS" if ok else "FAIL"), name, detail)
        failures += 0 if ok else 1

    record = parse_datagram(single)
    check("single line", record is not None and record["seq"] == 3 and record["temp"] == 24.12)

    records = list(records_from_lines([single] + noise))
    check("single yields one", len(records) == 1 and records[0]["seq"] == 3)

    records = list(records_from_lines([batch_head, batch_tail] + noise))
    check(
        "batch merges continuation",
        len(records) == 1 and records[0]["seq"] == 2 and "\n" in records[0]["raw"],
    )

    records = list(records_from_lines(noise))
    check("noise ignored", records == [])

    two = list(records_from_lines([single, batch_head, batch_tail]))
    check("two datagrams", len(two) == 2 and two[1]["seq"] == 2)

    print(f"self-test: {5 - failures}/5 passed")
    return 1 if failures else 0


def open_port(port: str):
    import serial  # local import so self-test works without pyserial

    handle = serial.Serial()
    handle.port = port
    handle.baudrate = 115200
    handle.timeout = 0.3
    handle.write_timeout = 1.0
    handle.dtr = False
    handle.rts = False
    handle.open()
    return handle


def run_init(port: str) -> int:
    handle = open_port(port)
    try:
        for command in INIT_SEQUENCE:
            handle.write((command + "\r\n").encode())
            handle.read(512)
            print("sent:", command)
    finally:
        handle.close()
    return 0


def run_listen(port: str, exp: str, seconds: float, outdir: Path, inject: str = "") -> int:
    import time

    handle = open_port(port)
    if inject:
        handle.write((inject + "\r\n").encode())
        print("injected:", inject)
    target = outdir / f"{exp}.csv"
    deadline = time.time() + seconds
    count = 0
    pending = None

    def emit(record):
        nonlocal count
        append_csv(target, record, exp)
        count += 1
        print(f"[{count}] {record['exp']} seq={record['seq']} from {record['src']}")

    try:
        buffer = b""
        while time.time() < deadline:
            buffer += handle.read(4096)
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                line = raw.decode("utf-8", "replace")
                record = parse_datagram(line)
                if record is not None:
                    if pending is not None:
                        emit(pending)
                    pending = record
                    continue
                stripped = line.strip()
                if pending is not None and stripped.startswith("{"):
                    pending["raw"] += "\n" + stripped
                    _merge_json(pending, stripped)
                    continue
                if pending is not None:
                    emit(pending)
                    pending = None
        if pending is not None:
            emit(pending)
    finally:
        handle.close()
    print(f"captured {count} datagrams -> {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    init = sub.add_parser("init", help="bring the gateway network + UDP bind up")
    init.add_argument("--port", required=True)

    listen = sub.add_parser("listen", help="tail the gateway console and log datagrams")
    listen.add_argument("--port", required=True)
    listen.add_argument("--exp", required=True)
    listen.add_argument("--seconds", type=float, default=1800)
    listen.add_argument("--outdir", type=Path, default=Path("results"))
    listen.add_argument("--inject", default="", help="one CLI command to send right after opening (bring-up)")

    self_test_cmd = sub.add_parser("self-test", help="run parser unit checks")
    self_test_cmd.set_defaults()

    args = parser.parse_args(argv)
    if args.cmd == "init":
        return run_init(args.port)
    if args.cmd == "listen":
        return run_listen(args.port, args.exp, args.seconds, args.outdir, args.inject)
    return self_test()


if __name__ == "__main__":
    sys.exit(main())
