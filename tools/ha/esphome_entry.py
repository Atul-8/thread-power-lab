#!/usr/bin/env python3
"""Make HA talk to whichever ESPHome cell is currently flashed.

Every cell is the same C5 board, so the Thread (mesh-local) address is identical across cells;
only the device *name* changes. HA's ESPHome integration therefore ends up holding a stale entry
whose host points at the board while its stored name belongs to a previous cell — the entities go
unavailable and no new entry appears. This tool removes the stale entries and creates a fresh one
for the expected device name against the known Thread address.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HA_DIR = ROOT / "tools" / "ha"
sys.path.insert(0, str(HA_DIR))
spec = importlib.util.spec_from_file_location("ha_login", HA_DIR / "ha_login.py")
ha_login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ha_login)

DEFAULT_HOST = "fd45:92e0:ab33:1:a584:70be:c02d:290a"
DEFAULT_PORT = 6053


def entries(token: str, domain: str = "esphome") -> list[dict]:
    replies = asyncio.run(ha_login._ws(token, [{"type": "config_entries/get"}]))
    return [entry for entry in (replies[0].get("result") or [])
            if entry.get("domain") == domain]


def remove(token: str, entry_id: str) -> dict:
    return asyncio.run(ha_login._ws(token, [{"type": "config_entries/remove",
                                             "entry_id": entry_id}]))[0]


def create(token: str, host: str, port: int) -> dict:
    started = asyncio.run(ha_login._ws(token, [{"type": "config_entries/flow",
                                                "handler": "esphome"}]))[0]
    flow_id = started.get("flow_id")
    if not flow_id:
        return {"ok": False, "step": "start", "reply": started}
    reply = asyncio.run(ha_login._ws(token, [{"type": "config_entries/flow/progress",
                                              "flow_id": flow_id,
                                              "user_input": {"host": host, "port": port}}]))[0]
    return {"ok": reply.get("type") == "result", "step": "user", "flow_id": flow_id,
            "reply": reply}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cell", required=True, help="expected device name, e.g. esphome-s2-sleep")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--keep", action="store_true", help="do not remove existing entries")
    parser.add_argument("--wait", type=float, default=60.0,
                        help="seconds to wait for an entity of this cell to appear")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    token = ha_login.token()
    removed = []
    if not args.keep:
        for entry in entries(token):
            reply = remove(token, entry["entry_id"])
            removed.append({"title": entry.get("title"), "reply": reply.get("type")})
    created = create(token, args.host, args.port)

    appeared: list[str] = []
    deadline = time.monotonic() + args.wait
    while time.monotonic() < deadline:
        status, body = ha_login._request("GET", "/api/states", token=token)
        if status == 200:
            wanted = args.cell.replace("-", "_")
            appeared = [state["entity_id"] for state in body
                        if wanted in state.get("entity_id", "")
                        and state.get("state") not in ("unavailable", "unknown")]
        if appeared:
            break
        time.sleep(5)

    report = {"cell": args.cell, "removed": removed, "create": created,
              "entities": sorted(set(appeared)), "ok": bool(appeared)}
    if args.json:
        print(json.dumps(report, indent=1, ensure_ascii=False))
    else:
        print(f"cell {args.cell}: {'OK' if report['ok'] else 'NO ENTITIES'}")
        print(f"  removed {len(removed)} stale entry/entries; create={created.get('ok')}")
        print(f"  entities: {report['entities'][:4]}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
