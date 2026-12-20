#!/usr/bin/env python3
"""Matter node / entity / diagnostics query via the ha_login token channel.

Usage (env HA_USER/HA_PASS, or tools/ha/ha_login.py conventions):
  python tools/ha/matter_query.py states            # matter-related entities
  python tools/ha/matter_query.py node              # node endpoints + clusters
  python tools/ha/matter_query.py value 1/1026/0    # one attribute value
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location(
    "ha_login", os.path.join(REPO, "tools", "ha", "ha_login.py"))
ha_login = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ha_login)

MATTER_ENTRY = "01M9GBYC5SPNHQHG01NQXHEQNQ"


def states(token: str) -> list[dict]:
    status, all_states = ha_login._request("GET", "/api/states", token=token)
    return [s for s in all_states
            if ("matter" in s["entity_id"].lower() or "test_product" in s["entity_id"])
            and not s["entity_id"].startswith("update.")]


def node_attrs(token: str) -> dict:
    status, diag = ha_login._request(
        "GET", f"/api/diagnostics/config_entry/{MATTER_ENTRY}", token=token)
    node = ((diag.get("data") or {}).get("server") or {}).get("nodes", [{}])[0]
    return node.get("attributes", {})


def main() -> int:
    token = ha_login.token()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "states"
    if cmd == "states":
        for s in states(token):
            a = s.get("attributes") or {}
            print(f"{s['entity_id']} = {s['state']} [{a.get('device_class','')}] "
                  f"last_updated={(s.get('last_updated') or '')[:19]}")
        return 0
    if cmd == "node":
        attrs = node_attrs(token)
        eps: dict = {}
        for key in attrs:
            eps.setdefault(key.split("/")[0], set()).add(key.split("/")[1])
        for ep in sorted(eps, key=int):
            print(f"endpoint {ep}: clusters {sorted(eps[ep])}")
        return 0
    if cmd == "value" and len(sys.argv) > 2:
        path = sys.argv[2]
        print(f"{path} = {json.dumps(node_attrs(token).get(path, '<absent>'))}")
        return 0
    print("usage: matter_query.py states|node|value <ep/cluster/attr>")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
