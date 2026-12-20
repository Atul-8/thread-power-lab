"""Desktop shell: run the control server and show its UI inside a WebView2 window.

pywebview (EdgeChromium backend) gives a real desktop window around the local page, so the
UI can be HTML/Canvas while this stays a normal double-clickable app.  If pywebview cannot
initialise (missing runtime, frozen env), we fall back to Edge's ``--app`` mode, which is
still a chrome-less window with the same page.

Usage::

    python -m src.presentation.webview_app [--port 8767] [--session-dir out/sessions]
                                           [--headless] [--browser-fallback]
"""

from __future__ import annotations

import argparse
import pathlib
import socket
import subprocess
import sys
import threading
import time


def _wait_port(port: int, timeout_s: float = 20.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        with socket.socket() as sock:
            sock.settimeout(0.4)
            try:
                sock.connect(("127.0.0.1", port))
                return True
            except OSError:
                time.sleep(0.2)
    return False


def _serve(port: int, session_dir: str) -> threading.Thread:
    from .webui.server import create_app

    import uvicorn

    app, state = create_app(session_dir)
    state.ensure_started()

    def run() -> None:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")

    thread = threading.Thread(target=run, name="webui-server", daemon=True)
    thread.start()
    return thread


def _serve_blocking(port: int, session_dir: str) -> None:
    """Run the server on the main thread.

    Background-thread servers can be reaped silently when the hosting shell/job ends;
    for headless automation we want the process lifetime to *be* the server lifetime.
    """
    from .webui.server import create_app

    import uvicorn

    app, state = create_app(session_dir)
    state.ensure_started()
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    finally:
        state.shutdown()


def _edge_path() -> str | None:
    for candidate in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ):
        if pathlib.Path(candidate).exists():
            return candidate
    return None


def _open_in_edge_app(url: str) -> bool:
    """Chrome-less Edge window: same page, no address bar. Used when pywebview is absent."""
    edge = _edge_path()
    if not edge:
        print("[!] 没找到 Edge，无法回退。请用浏览器打开 " + url)
        return False
    profile = pathlib.Path("out/edge-app-profile")
    profile.mkdir(parents=True, exist_ok=True)
    print(f"[i] pywebview 不可用，改用 Edge --app 模式（无地址栏窗口）\n    {url}")
    subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={profile.resolve()}",
                      "--window-size=1400,960"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IoT Power CC 桌面上位机（WebView2）")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--session-dir", default="out/sessions")
    parser.add_argument("--headless", action="store_true",
                        help="只起服务不出窗口（CI/自动化用）")
    parser.add_argument("--browser-fallback", action="store_true",
                        help="强制使用 Edge --app 模式")
    args = parser.parse_args(argv)

    if args.headless:
        # 主线程直接跑服务：进程寿命 == 服务寿命，不会被宿主的线程回收静默带走
        print(f"[i] headless：服务跑在主线程，端口 {args.port}（Ctrl+C 结束）")
        try:
            _serve_blocking(args.port, args.session_dir)
        except KeyboardInterrupt:
            return 0
        return 0

    _serve(args.port, args.session_dir)
    if not _wait_port(args.port):
        print("[!] 本地服务启动超时", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{args.port}/"
    print(f"[i] 服务已就绪：{url}")

    if args.browser_fallback:
        _open_in_edge_app(url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    try:
        import webview  # pywebview

        window = webview.create_window(
            "IoT Power CC · 功耗检测", url,
            width=1400, height=960, min_size=(1000, 700),
            background_color="#0d1117",
        )
        webview.start()  # 阻塞直到窗口关闭
        return 0
    except Exception as exc:  # noqa: BLE001 - 任何 webview 初始化失败都回退
        print(f"[!] pywebview 启动失败：{exc}")
        if not _open_in_edge_app(url):
            return 1
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())