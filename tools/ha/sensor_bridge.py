#!/usr/bin/env python3
"""Upload device sensor reports to Home Assistant over MQTT (no third-party deps).

Reads JSON reports the device emits — either on its own console
(`app: sent {"exp":...}`) or through the serial gateway
(`<n> bytes from <addr> <port> {"exp":...}`) — and publishes them as HA
sensor entities (temperature / humidity / pressure / gas resistance), the same
value set the reference project reports.

Usage:
    sensor_bridge.py listen --port COM56 --user <user> --password <pass>
    sensor_bridge.py replay --file samples.txt --user <user> --password <pass>
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import struct
import sys
import time
from pathlib import Path

JSON_RE = re.compile(r'(\{"exp":.*?\})')

UNITS = {
    "temp": ("Temperature", "°C", "temperature", "measurement"),
    "hum": ("Humidity", "%", "humidity", "measurement"),
    "press": ("Pressure", "hPa", "atmospheric_pressure", "measurement"),
    "gas": ("Gas resistance", "ohm", None, "measurement"),
}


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
            utf8("MQTT") + bytes([4, 0xC2]) + struct.pack(">H", 60)
            + utf8(client_id) + utf8(user) + utf8(password)
        )
        self.sock.sendall(bytes([0x10]) + encode_length(len(payload)) + payload)

    def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        body = utf8(topic) + payload.encode()
        self.sock.sendall(bytes([0x30 | (1 if retain else 0)]) + encode_length(len(body)) + body)

    def close(self) -> None:
        try:
            self.sock.sendall(bytes([0xE0, 0x00]))
        finally:
            self.sock.close()


def parse_report(line: str) -> dict | None:
    match = JSON_RE.search(line)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


class Publisher:
    def __init__(self, host: str, port: int, user: str, password: str):
        self.client = MqttClient(host, port, f"tpw-sensor-{int(time.time())}", user, password)
        self.announced: set[str] = set()

    def announce(self, exp: str) -> None:
        if exp in self.announced:
            return
        device = {
            "identifiers": [f"tpw_{exp}"],
            "name": f"Thread power lab / {exp}",
            "manufacturer": "Seeed",
            "model": "XIAO ESP32-C5 + Grove BME680",
        }
        for key, (name, unit, device_class, state_class) in UNITS.items():
            config = {
                "name": name,
                "unique_id": f"tpw_{exp}_{key}",
                "state_topic": f"tpw/{exp}/sensors",
                "value_template": f"{{{{ value_json.{key} }}}}",
                "availability_topic": f"tpw/{exp}/availability",
                "unit_of_measurement": unit,
                "state_class": state_class,
                "device": device,
            }
            if device_class:
                config["device_class"] = device_class
            self.client.publish(f"homeassistant/sensor/tpw_{exp}/{key}/config", json.dumps(config), retain=True)
        self.client.publish(f"tpw/{exp}/availability", "online", retain=True)
        self.announced.add(exp)
        print(f"announced {exp}")

    def push(self, report: dict) -> None:
        exp = str(report.get("exp", "unknown"))
        self.announce(exp)
        state = {
            "temp": report.get("temp"),
            "hum": report.get("hum"),
            "press": report.get("press"),
            "gas": report.get("gas"),
            "seq": report.get("seq"),
        }
        self.client.publish(f"tpw/{exp}/sensors", json.dumps(state), retain=True)
        print(f"[{exp}] seq={state['seq']} temp={state['temp']} hum={state['hum']} press={state['press']} gas={state['gas']}")


def run_replay(path: Path, publisher: Publisher) -> int:
    for line in path.read_text(encoding="utf-8").splitlines():
        report = parse_report(line)
        if report:
            publisher.push(report)
    return 0


def run_listen(port: str, publisher: Publisher) -> int:
    import serial

    handle = serial.Serial()
    handle.port = port
    handle.baudrate = 115200
    handle.timeout = 0.3
    handle.dtr = False
    handle.rts = False
    handle.open()
    print(f"listening on {port}")
    buffer = b""
    try:
        while True:
            buffer += handle.read(4096)
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                report = parse_report(raw.decode("utf-8", "replace"))
                if report:
                    publisher.push(report)
    except KeyboardInterrupt:
        pass
    finally:
        handle.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["listen", "replay"])
    parser.add_argument("--port", default="COM56")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--host", default="homeassistant.local")
    parser.add_argument("--mqtt-port", type=int, default=1883)
    parser.add_argument("--user", required=True)
    parser.add_argument("--password", required=True)
    args = parser.parse_args(argv)

    publisher = Publisher(args.host, args.mqtt_port, args.user, args.password)
    try:
        if args.mode == "replay":
            if not args.file:
                raise SystemExit("--file is required for replay")
            return run_replay(args.file, publisher)
        return run_listen(args.port, publisher)
    finally:
        publisher.client.close()


if __name__ == "__main__":
    sys.exit(main())
