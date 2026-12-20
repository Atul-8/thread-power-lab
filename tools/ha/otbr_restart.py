#!/usr/bin/env python3
"""Restart the OTBR addon (clears SRP leases; use when a re-flashed device
hits SRP 'Duplicated' on re-registration).

Usage (env HA_USER/HA_PASS): python tools/ha/otbr_restart.py [--wait 60]
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location(
    "ha_login", os.path.join(REPO, "tools", "ha", "ha_login.py"))
ha_login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ha_login)

SLUG = "core_openthread_border_router"


async def ws(token: str, endpoint: str, method: str = "get"):
    import websockets

    async with websockets.connect(ha_login.WS, open_timeout=15) as sock:
        json.loads(await sock.recv())
        await sock.send(json.dumps({"type": "auth", "access_token": token}))
        json.loads(await sock.recv())
        await sock.send(json.dumps({"id": 1, "type": "supervisor/api",
                                    "endpoint": endpoint, "method": method}))
        while True:
            reply = json.loads(await sock.recv())
            if reply.get("id") == 1:
                return reply


if __name__ == "__main__":
    wait_s = 60
    if "--wait" in sys.argv:
        wait_s = int(sys.argv[sys.argv.index("--wait") + 1])
    token = ha_login.token()
    reply = asyncio.run(ws(token, f"/addons/{SLUG}/restart", "post"))
    print("restart:", json.dumps(reply, ensure_ascii=False)[:120])
    time.sleep(wait_s)
    print(f"OTBR restarted, waited {wait_s}s")
