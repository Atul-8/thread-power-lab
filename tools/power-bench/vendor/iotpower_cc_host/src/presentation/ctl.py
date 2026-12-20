"""`ctl` subcommand: drive a running instance from scripts (no device access needed).

Design point: this talks HTTP to the control server, so an automation script in any
language can do the same with curl.  Exit code is 0 on success and 1 on failure, and every
command prints one JSON object — that is what makes it usable from other tools.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

DEFAULT_BASE = "http://127.0.0.1:8767"


class CtlError(RuntimeError):
    pass


def _request(base: str, path: str, payload: dict | None = None,
             timeout: float = 30.0) -> dict:
    url = base.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(detail)
            message = parsed.get("error") or parsed.get("detail") or detail
            code = parsed.get("code", "")
        except json.JSONDecodeError:
            message, code = detail, ""
        raise CtlError(f"{exc.code} {code} {message}".strip()) from exc
    except urllib.error.URLError as exc:
        raise CtlError(
            f"连不上控制服务 {url}（{exc.reason}）。先启动：run.bat 或 "
            "python -m src.presentation.webview_app --headless"
        ) from exc
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise CtlError(f"返回不是 JSON：{body[:200]}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ctl", description="IoT Power CC 自动化控制")
    parser.add_argument("--base", default=DEFAULT_BASE, help=f"控制服务地址（默认 {DEFAULT_BASE}）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="开始采集（新建会话）")
    p_start.add_argument("--name", default="", help="会话名称")

    sub.add_parser("stop", help="结束采集（当前会话结账）")

    p_rename = sub.add_parser("rename", help="重命名数据集")
    p_rename.add_argument("run_id")
    p_rename.add_argument("name")

    p_export = sub.add_parser("export", help="导出分析报告 zip")
    p_export.add_argument("run_id", nargs="?", default="latest")
    p_export.add_argument("--out", default=None, help="输出目录（默认 <sessions>/../exports）")

    p_status = sub.add_parser("status", help="查询状态")
    p_status.add_argument("--json", action="store_true", help="只输出 JSON")

    sub.add_parser("sessions", help="列出会话")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    base = args.base
    try:
        if args.command == "start":
            result = _request(base, "/api/session/start", {"name": args.name})
        elif args.command == "stop":
            result = _request(base, "/api/session/stop", {})
        elif args.command == "rename":
            result = _request(base, "/api/session/rename",
                              {"run_id": args.run_id, "name": args.name})
        elif args.command == "export":
            payload = {"run_id": args.run_id}
            if args.out:
                payload["out_dir"] = args.out
            result = _request(base, "/api/session/export", payload)
        elif args.command == "status":
            result = _request(base, "/api/status")
        else:  # sessions
            result = _request(base, "/api/sessions")
    except CtlError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        print(f"[错误] {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=1))
    if args.command == "status" and not getattr(args, "json", False):
        stats = result.get("stats", {})
        run = result.get("run", {})
        print(f"[状态] 连接={'是' if result.get('connected') else '否'} "
              f"采集={'是' if result.get('session_running') else '否'} "
              f"会话={run.get('run_id', '-')}「{run.get('name', '')}」 "
              f"累计={stats.get('energy_wh', 0):.5f} Wh "
              f"V={stats.get('v_last', 0):.3f} I={stats.get('i_last', 0) * 1000:.2f} mA "
              f"P={stats.get('p_last', 0):.3f} W", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())