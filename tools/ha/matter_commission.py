#!/usr/bin/env python3
"""Commission / inspect Matter nodes through Home Assistant's matter integration.

The device is already provisioned onto Thread (dataset baked into flash), so commissioning
runs over IPv6 with network_only=true: HA's matter server talks to the device directly
instead of doing BLE provisioning.

Usage (env HA_USER/HA_PASS):
  python tools/ha/matter_commission.py commission 34970112332
  python tools/ha/matter_commission.py commission 34970112332 --ble        # full BLE commissioning
  python tools/ha/matter_commission.py nodes                              # list known nodes
  python tools/ha/matter_commission.py states                             # matter entities + values
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location(
    "ha_login", os.path.join(REPO, "tools", "ha", "ha_login.py"))
ha_login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ha_login)

DEFAULT_CODE = "34970112332"  # esp-matter default: passcode 20202021, discriminator 0xF00


async def _send(message: dict, timeout_s: float) -> dict:
    import websockets

    ident = 1
    message = {**message, "id": ident}
    async with websockets.connect(ha_login.WS, open_timeout=15) as sock:
        json.loads(await sock.recv())
        await sock.send(json.dumps({"type": "auth", "access_token": ha_login.token()}))
        json.loads(await sock.recv())
        await sock.send(json.dumps(message))
        while True:
            reply = json.loads(await asyncio.wait_for(sock.recv(), timeout=timeout_s))
            if reply.get("id") == ident:
                return reply


def commission(code: str, network_only: bool, timeout_s: float) -> int:
    message = {"type": "matter/commission", "code": code, "network_only": network_only}
    try:
        reply = asyncio.run(_send(message, timeout_s))
    except asyncio.TimeoutError:
        print(f"TIMEOUT after {timeout_s:g}s — no reply from matter server "
              f"(device not advertising / not on Thread?)")
        return 2
    if reply.get("success"):
        print(f"commission OK: {json.dumps(reply.get('result'), ensure_ascii=False)}")
        return 0
    print(f"commission FAILED: {json.dumps(reply, ensure_ascii=False)[:600]}")
    return 1


def nodes(timeout_s: float = 30.0) -> int:
    try:
        reply = asyncio.run(_send({"type": "matter/nodes"}, timeout_s))
    except asyncio.TimeoutError:
        print("TIMEOUT waiting for matter/nodes")
        return 2
    print(json.dumps(reply.get("result", reply), ensure_ascii=False, indent=1)[:4000])
    return 0


def states() -> int:
    token = ha_login.token()
    status, all_states = ha_login._request("GET", "/api/states", token=token)
    rows = [s for s in all_states
            if "test_product" in s["entity_id"] or "matter" in s["entity_id"].lower()]
    for state in rows:
        if state["entity_id"].startswith("update."):
            continue
        attrs = state.get("attributes") or {}
        print(f"{state['entity_id']} = {state['state']} "
              f"[{attrs.get('device_class', '')}] last_updated={(state.get('last_updated') or '')[:19]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    com = sub.add_parser("commission")
    com.add_argument("code", nargs="?", default=DEFAULT_CODE)
    com.add_argument("--ble", action="store_true", help="full commissioning instead of network-only")
    com.add_argument("--timeout", type=float, default=180.0)
    sub.add_parser("nodes")
    sub.add_parser("states")
    args = parser.parse_args(argv)

    if args.cmd == "commission":
        return commission(args.code, not args.ble, args.timeout)
    if args.cmd == "nodes":
        return nodes()
    return states()


if __name__ == "__main__":
    sys.exit(main())
