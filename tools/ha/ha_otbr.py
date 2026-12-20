#!/usr/bin/env python3
"""Read/diagnose the HA OpenThread Border Router app via the HA API.

Token: HA_TOKEN env or HA_TOKEN_FILE (when set). Never printed.
Usage: python tools/ha/ha_otbr.py info|logs|stats|start|stop|restart
       python tools/ha/ha_otbr.py set --flow-control off --device <path> --rest-port 8081

注：HAOS 的 Core 监听在 **80** 端口（不是默认 8123）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = os.environ.get("HA_URL", "http://homeassistant.local").rstrip("/")
SLUG = "core_openthread_border_router"
TOKEN_FILE = Path(os.environ["HA_TOKEN_FILE"]) if os.environ.get("HA_TOKEN_FILE") else None


def token() -> str:
    value = os.environ.get("HA_TOKEN", "").strip()
    if not value and TOKEN_FILE is not None and TOKEN_FILE.is_file():
        value = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if not value:
        raise SystemExit("missing HA token: set HA_TOKEN or HA_TOKEN_FILE")
    return value


def call(path: str, method: str = "GET", body: dict | None = None) -> tuple[int, str]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"{BASE}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token()}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def addon(path: str) -> str:
    return f"/api/hassio/addons/{SLUG}/{path}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("info", "logs", "stats", "start", "stop", "restart"):
        sub.add_parser(name)
    setter = sub.add_parser("set")
    setter.add_argument("--device")
    setter.add_argument("--flow-control", choices=("on", "off"))
    setter.add_argument("--rest-port", type=int)
    args = parser.parse_args(argv)

    if args.command == "info":
        status, text = call(addon("info"))
        if status == 200:
            info = json.loads(text)["data"]
            print(json.dumps({k: info.get(k) for k in ("state", "version", "options", "network", "ports", "host_network")}, indent=2))
        else:
            print(status, text)
        return 0 if status == 200 else 1

    if args.command == "logs":
        status, text = call(addon("logs"))
        print(text[-6000:] if status == 200 else f"{status} {text}")
        return 0 if status == 200 else 1

    if args.command == "stats":
        status, text = call(addon("stats"))
        print(text if status == 200 else f"{status} {text}")
        return 0 if status == 200 else 1

    if args.command in ("start", "stop", "restart"):
        status, text = call(addon(args.command), method="POST")
        print(status, text[:500])
        return 0 if status == 200 else 1

    if args.command == "set":
        status, text = call(addon("info"))
        if status != 200:
            print(status, text)
            return 1
        options = json.loads(text)["data"].get("options", {})
        if args.device:
            options["device"] = args.device
        if args.flow_control:
            options["flow_control"] = args.flow_control == "on"
        if args.rest_port:
            network = json.loads(text)["data"].get("network") or {}
            network["8081/tcp"] = args.rest_port
            status, text = call(addon("options"), method="POST", body={"network": network})
            print("network", status, text[:300])
        status, text = call(addon("options"), method="POST", body={"options": options})
        print("options", status, text[:500])
        return 0 if status == 200 else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())