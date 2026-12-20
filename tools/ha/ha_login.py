#!/usr/bin/env python3
"""HA access helper: login flow -> token -> core API / supervisor addons / diagnostics.

Why a login flow instead of a long-lived token: the test HAOS account can mint an
access token on demand; nothing secret is stored in this repo.

Env:
    HA_URL   base URL (default http://homeassistant.local — HA listens on 80, not 8123)
    HA_USER  account name
    HA_PASS  password

Usage:
    python tools/ha/ha_login.py status
    python tools/ha/ha_login.py addons
    python tools/ha/ha_login.py diagnostics otbr|thread
    python tools/ha/ha_login.py token          # prints only length, never the token
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = os.environ.get("HA_URL", "http://homeassistant.local").rstrip("/")
WS = BASE.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never use HTTP_PROXY for LAN


def _request(method: str, path: str, data=None, form: bool = False, token: str | None = None):
    body = ctype = None
    if data is not None:
        if form:
            body, ctype = urllib.parse.urlencode(data).encode(), "application/x-www-form-urlencoded"
        else:
            body, ctype = json.dumps(data).encode(), "application/json"
    request = urllib.request.Request(BASE + path, data=body, method=method)
    if ctype:
        request.add_header("Content-Type", ctype)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with _OPENER.open(request, timeout=30) as response:
            raw = response.read().decode("utf-8", "replace")
            try:
                return response.status, json.loads(raw)
            except json.JSONDecodeError:
                return response.status, raw
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:300]


def token() -> str:
    user, password = os.environ.get("HA_USER"), os.environ.get("HA_PASS")
    if not user or not password:
        raise SystemExit("set HA_USER and HA_PASS")
    status, flow = _request("POST", "/auth/login_flow",
                            {"client_id": BASE + "/", "handler": ["homeassistant", None],
                             "redirect_uri": BASE + "/"})
    if status != 200:
        raise SystemExit(f"login_flow {status}: {flow}")
    status, step = _request("POST", "/auth/login_flow/" + flow["flow_id"],
                            {"client_id": BASE + "/", "username": user, "password": password})
    if status != 200 or step.get("type") != "create_entry":
        raise SystemExit(f"credential step {status}: {step.get('errors')}")
    status, session = _request("POST", "/auth/token",
                               {"client_id": BASE + "/", "grant_type": "authorization_code",
                                "code": step["result"]}, form=True)
    if status != 200:
        raise SystemExit(f"token {status}")
    return session["access_token"]


async def _ws(token_value: str, messages: list[dict]) -> list[dict]:
    import websockets

    replies: list[dict] = []
    async with websockets.connect(WS, open_timeout=15) as sock:
        json.loads(await sock.recv())
        await sock.send(json.dumps({"type": "auth", "access_token": token_value}))
        json.loads(await sock.recv())
        for ident, message in enumerate(messages, start=1):
            message["id"] = ident
            await sock.send(json.dumps(message))
            while True:
                reply = json.loads(await sock.recv())
                if reply.get("id") == ident:
                    replies.append(reply)
                    break
    return replies


def _shape(value, prefix=""):
    if isinstance(value, dict):
        return {key: _shape(item, f"{prefix}.{key}") for key, item in value.items()}
    if isinstance(value, str) and len(value) > 48:
        return f"<str len={len(value)} head={value[:20]}…>"
    return value


def cmd_status(token_value: str) -> int:
    status, config = _request("GET", "/api/config", token=token_value)
    print(f"core: {status} version={config.get('version') if isinstance(config, dict) else config}")
    replies = asyncio.run(_ws(token_value, [
        {"type": "supervisor/api", "endpoint": "/supervisor/info", "method": "get"},
        {"type": "supervisor/api", "endpoint": "/addons", "method": "get"},
    ]))
    info = (replies[0].get("result") or {})
    print(f"supervisor: {info.get('version')} healthy={info.get('healthy')}")
    addons = (replies[1].get("result") or {}).get("addons") or []
    for addon in addons:
        print(f"  {addon.get('slug'):42} {addon.get('state')}")
    return 0


def cmd_addons(token_value: str) -> int:
    replies = asyncio.run(_ws(token_value, [
        {"type": "supervisor/api", "endpoint": "/addons", "method": "get"}]))
    for addon in (replies[0].get("result") or {}).get("addons") or []:
        print(json.dumps({k: addon.get(k) for k in ("slug", "name", "state", "version")},
                         ensure_ascii=False))
    return 0


def cmd_diagnostics(token_value: str, domain: str) -> int:
    entries = asyncio.run(_ws(token_value, [{"type": "config_entries/get"}]))[0].get("result") or []
    matches = [e for e in entries if e.get("domain") == domain]
    if not matches:
        print(f"no config entry for domain {domain}")
        return 1
    for entry in matches:
        status, body = _request("GET", f"/api/diagnostics/config_entry/{entry['entry_id']}",
                                token=token_value)
        print(f"=== {domain} / {entry.get('title')} / {status} ===")
        if status == 200 and isinstance(body, dict):
            print(json.dumps(_shape(body.get("data") or {}), ensure_ascii=False, indent=2)[:2000])
    return 0


def cmd_datasets(token_value: str, write_tlv: str | None, match: str | None) -> int:
    """列出 Thread dataset；可把某个网络的 TLV 写进文件（不回显密钥）。"""
    listed = asyncio.run(_ws(token_value, [{"type": "thread/list_datasets"}]))[0].get("result") or {}
    datasets = listed.get("datasets") or []
    if not datasets:
        print("no thread datasets")
        return 1
    for item in datasets:
        meta = {k: item.get(k) for k in ("dataset_id", "network_name", "channel", "pan_id",
                                         "extended_pan_id", "preferred_extended_pan_id") if k in item}
        print(json.dumps(meta, ensure_ascii=False))
    if not write_tlv:
        return 0
    target = next((d for d in datasets if match and str(d.get("network_name", "")).lower() == match.lower()),
                  datasets[0] if not match else None)
    if target is None:
        print(f"no dataset named {match!r}; known: {[d.get('network_name') for d in datasets]}")
        return 1
    reply = asyncio.run(_ws(token_value, [{"type": "thread/get_dataset_tlv",
                                           "dataset_id": target["dataset_id"]}]))[0]
    tlv = (reply.get("result") or {})
    if isinstance(tlv, dict):
        tlv = tlv.get("dataset_tlv") or tlv.get("tlv")
    if not isinstance(tlv, str) or not tlv:
        print("dataset TLV missing in reply")
        return 1
    path = Path(write_tlv)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tlv.strip() + "\n", encoding="utf-8")
    print(f"wrote TLV for {target.get('network_name')!r}: {len(tlv)} hex chars -> {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("addons")
    sub.add_parser("token")
    diag = sub.add_parser("diagnostics")
    diag.add_argument("domain", choices=("thread", "otbr", "matter", "mqtt"))
    ds = sub.add_parser("datasets", help="list thread datasets; optionally save one TLV to a file")
    ds.add_argument("--write-tlv", default=None, help="把选中的 dataset TLV 写进这个文件（不回显内容）")
    ds.add_argument("--match", default=None, help="按 network_name 选（默认第一个）")
    args = parser.parse_args(argv)

    if args.command == "token":
        print(f"token ok, len={len(token())}")
        return 0
    token_value = token()
    if args.command == "status":
        return cmd_status(token_value)
    if args.command == "addons":
        return cmd_addons(token_value)
    if args.command == "datasets":
        return cmd_datasets(token_value, args.write_tlv, args.match)
    return cmd_diagnostics(token_value, args.domain)


if __name__ == "__main__":
    sys.exit(main())
