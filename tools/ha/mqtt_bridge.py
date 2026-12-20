#!/usr/bin/env python3
"""Publish IoT Power CC samples to Home Assistant over MQTT (no third-party deps).

Tails the newest `samples-*.csv` written by the vendored IoT Power monitor and
publishes retained discovery configs plus live state topics, so HA shows a
device with current / voltage / power entities.

Usage:
    mqtt_bridge.py --session-dir .tmp_probe --host homeassistant.local --user <user> --password <pass>
"""

from __future__ import annotations

import argparse
import csv
import json
import socket
import struct
import sys
import time
from pathlib import Path


def encode_length(value: int) -> bytes:
    out = bytearray()
    while True:
        digit = value % 128
        value //= 128
        if value:
            digit |= 0x80
        out.append(digit)
        if not value:
            return bytes(out)


def utf8(text: str) -> bytes:
    raw = text.encode()
    return struct.pack(">H", len(raw)) + raw


class MqttClient:
    def __init__(self, host: str, port: int, client_id: str, user: str, password: str):
        self.sock = socket.create_connection((host, port), timeout=10)
        payload = (
            utf8("MQTT")
            + bytes([4, 0xC2])
            + struct.pack(">H", 60)
            + utf8(client_id)
            + utf8(user)
            + utf8(password)
        )
        self._send(0x10, payload)

    def _send(self, header: int, payload: bytes) -> None:
        self.sock.sendall(bytes([header]) + encode_length(len(payload)) + payload)

    def publish(self, topic: str, payload: str, retain: bool = True) -> None:
        body = utf8(topic) + (payload.encode() if payload else b"")
        self._send(0x30 | (1 if retain else 0), body)

    def close(self) -> None:
        try:
            self._send(0xE0, b"")
        finally:
            self.sock.close()


DISCOVERY = {
    "current": {
        "name": "C5 current",
        "unit_of_measurement": "mA",
        "device_class": "current",
        "state_class": "measurement",
        "icon": "mdi:current-dc",
    },
    "voltage": {
        "name": "C5 voltage",
        "unit_of_measurement": "V",
        "device_class": "voltage",
        "state_class": "measurement",
    },
    "power": {
        "name": "C5 power",
        "unit_of_measurement": "mW",
        "device_class": "power",
        "state_class": "measurement",
    },
}


def newest_samples(session_dir: Path) -> Path | None:
    best: Path | None = None
    best_mtime = -1.0
    for candidate in session_dir.glob("*"):
        if not candidate.is_dir():
            continue
        for path in candidate.glob("samples-*.csv"):
            mtime = path.stat().st_mtime
            if mtime > best_mtime:
                best, best_mtime = path, mtime
    return best


def last_row(path: Path) -> dict | None:
    """Read only the tail of the CSV and parse the final complete row."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            window = min(size, 8192)
            handle.seek(size - window)
            chunk = handle.read().decode("utf-8", "replace")
        lines = [line for line in chunk.splitlines() if line.count(",") >= 6]
        if not lines:
            return None
        header_line = None
        with path.open("r", encoding="utf-8", newline="") as handle:
            header_line = handle.readline().strip().split(",")
        values = lines[-1].split(",")
        if len(values) != len(header_line):
            return None
        return dict(zip(header_line, values))
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-dir", type=Path, required=True)
    parser.add_argument("--host", default="homeassistant.local")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("--user", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--node", default="thread_power_c5")
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)

    client = MqttClient(args.host, args.port, f"tpw-{args.node}", args.user, args.password)
    device = {
        "identifiers": [args.node],
        "name": "Thread power lab / C5 (th0 L0)",
        "manufacturer": "Seeed",
        "model": "XIAO ESP32-C5",
    }
    for key, meta in DISCOVERY.items():
        config = {
            **meta,
            "unique_id": f"{args.node}_{key}",
            "state_topic": f"tpw/{args.node}/state",
            "value_template": f"{{{{ value_json.{key} }}}}",
            "availability_topic": f"tpw/{args.node}/availability",
            "device": device,
        }
        client.publish(f"homeassistant/sensor/{args.node}/{key}/config", json.dumps(config))
    client.publish(f"tpw/{args.node}/availability", "online")
    print("discovery published")

    published = 0
    try:
        while True:
            path = newest_samples(args.session_dir)
            row = last_row(path) if path else None
            if row:
                state = {
                    "current": round(float(row["i_avg"]) * 1000.0, 3),
                    "voltage": round(float(row["v_avg"]), 3),
                    "power": round(float(row["p_avg"]) * 1000.0, 3),
                }
                client.publish(f"tpw/{args.node}/state", json.dumps(state), retain=False)
                published += 1
                print(f"[{published}] {state}")
            if args.once:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
