"""Local control server: one FastAPI app that owns the device and serves the WebView UI.

Why one process: the USB interface is exclusive, so exactly one process may own it.  This
server *is* that owner; the WebView window and any automation script are just clients of
its HTTP/JSON API (default 127.0.0.1:8767).  Data streaming stays on its own port so a
misbehaving automation script cannot disturb the waveform feed.

Endpoints (stable contract — scripts depend on them)::

    GET  /api/status                  current run + live stats
    GET  /api/sessions                history list
    POST /api/session/start           {"name": "optional"}
    POST /api/session/stop
    POST /api/session/rename          {"run_id", "name"}
    POST /api/session/export          {"run_id", "out_dir": "optional"}
    GET  /api/analysis?run_id=...
    GET  /api/compare?run_a=...&run_b=...
    WS   /ws                          wave (10 Hz) + status (1 Hz)
"""

from __future__ import annotations

import asyncio
import contextlib
import pathlib
import time
from typing import Any

import numpy as np
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from ...interface.monitor import LongRunMonitor, MonitorConfig
from ...shared import constants as C

STATIC_DIR = pathlib.Path(__file__).parent / "static"
# 显示上限：6000 点。100 ms 窗口 = 1000 个真实样本 -> 点对点原样绘制（不降采样）。
# 1 s 窗口 = 10000 点 -> 6000 桶 min/max 包络（每桶保留极值，尖峰不丢）。
MAX_WAVE_POINTS = 6000
WAVE_PUSH_INTERVAL_S = 0.05  # 20 Hz 推送，界面才能显示 10 kHz 的实时感


# ----------------------------------------------------------------- payloads
class StartRequest(BaseModel):
    name: str = ""


class RenameRequest(BaseModel):
    run_id: str
    name: str


class ExportRequest(BaseModel):
    run_id: str
    out_dir: str | None = None


def _downsample(voltage: np.ndarray, current: np.ndarray, max_points: int) -> dict[str, object]:
    """Return wave payload; ``mode`` tells the UI whether points are raw or bucketed."""
    n = voltage.size
    if n == 0:
        return {"v": [], "i": [], "v_lo": [], "v_hi": [], "i_lo": [], "i_hi": [], "mode": "empty"}
    if n <= max_points:
        return {"v": voltage.tolist(), "i": current.tolist(),
                "v_lo": voltage.tolist(), "v_hi": voltage.tolist(),
                "i_lo": current.tolist(), "i_hi": current.tolist(), "mode": "full"}
    edges = np.linspace(0, n, max_points + 1).astype(int)
    v_lo = np.minimum.reduceat(voltage, edges[:-1])
    v_hi = np.maximum.reduceat(voltage, edges[:-1])
    i_lo = np.minimum.reduceat(current, edges[:-1])
    i_hi = np.maximum.reduceat(current, edges[:-1])
    return {
        "v": ((v_lo + v_hi) / 2).round(6).tolist(),
        "i": ((i_lo + i_hi) / 2).round(9).tolist(),
        "v_lo": v_lo.round(6).tolist(), "v_hi": v_hi.round(6).tolist(),
        "i_lo": i_lo.round(9).tolist(), "i_hi": i_hi.round(9).tolist(),
        "mode": "envelope",
        "bucket": float(n / max(1, max_points)),
    }


class ServiceState:
    """Owns the monitor so every request talks to the same acquisition."""

    def __init__(self, session_dir: pathlib.Path, alert_rules=None) -> None:
        self.session_dir = pathlib.Path(session_dir)
        self.config = MonitorConfig(
            session_dir=self.session_dir,
            resume_last=False,          # 控制面语义：start 就是新测量
            open_run_on_start=False,    # 服务起来先待命，等显式 start 才建会话
            serve_stream=True,
            stream_port=8766,
        )
        self.monitor = LongRunMonitor(self.config)
        self._started = False
        self.alerts = None
        if alert_rules:
            from ...interface.alerting import AlertEngine

            self.alerts = AlertEngine(alert_rules)

    # ------------------------------------------------------------ lifecycle
    def ensure_started(self) -> None:
        if not self._started:
            self.monitor.start()
            self._started = True

    def shutdown(self) -> None:
        with contextlib.suppress(Exception):
            self.monitor.stop()

    def _samples_per_second(self) -> float:
        """Measured sample rate over the last ~2 s (proves the link runs at 10 kHz)."""
        snap = self.monitor.snapshot()
        samples = int(snap.get("samples", 0) or 0)
        now = time.time()
        history = getattr(self, "_rate_history", None)
        if history is None:
            history = self._rate_history = []
        history.append((now, samples))
        while len(history) > 2 and now - history[0][0] > 2.5:
            history.pop(0)
        if len(history) < 2:
            return float(snap.get("sample_rate_hz", 0.0) or 0.0)
        t0, s0 = history[0]
        span = now - t0
        if span <= 0:
            return 0.0
        return max(0.0, (samples - s0) / span)

    @property
    def running(self) -> bool:
        snap = self.monitor.snapshot()
        return bool(snap.get("session_running")) and bool(snap.get("run_id"))

    # ---------------------------------------------------------------- query
    def status(self) -> dict[str, Any]:
        snap = self.monitor.snapshot()
        if self.alerts is not None:
            with contextlib.suppress(Exception):
                self.alerts.feed(snap)
            snap["alerts"] = [
                {"kind": a.kind.value, "message": a.message, "raised_at": a.raised_at,
                 "value": a.value, "threshold": a.threshold}
                for a in self.alerts.active()
            ]
        return {
            "connected": snap.get("connected", False),
            "session_running": bool(snap.get("run_id")) and bool(snap.get("session_running")),
            "run": {"run_id": snap.get("run_id", ""), "name": snap.get("run_name", ""),
                    "started_at": snap.get("run_started_at", 0.0),
                    "end_reason": snap.get("run_end_reason", "")},
            "stats": {
                "energy_wh": snap.get("energy_wh", 0.0),
                "energy_mwh": snap.get("energy_mwh", 0.0),
                "elapsed_s": snap.get("elapsed_s", 0.0),
                "average_power_w": snap.get("average_power_w", 0.0),
                "v_last": snap.get("v_last", 0.0),
                "i_last": snap.get("i_last", 0.0),
                "p_last": snap.get("p_last", 0.0),
                "sample_rate_hz": snap.get("sample_rate_hz", 0.0),
                "gaps": snap.get("gaps", 0),
                "journal_rows": snap.get("journal_rows", 0),
                "dropped_packets": snap.get("dropped_packets", 0),
                "v_min": snap.get("v_min", 0.0),
                "v_max": snap.get("v_max", 0.0),
                "i_max": snap.get("i_max", 0.0),
                "last_error": snap.get("last_error", ""),
                "stream_port": snap.get("stream_port", 0),
                # 极限采集健康度：实际每秒样本数（滑动）+ 单帧字节
                "samples_per_second": self._samples_per_second(),
                "frame_bytes": C.SAMPLE_FRAME_LEN,
                "frames_per_second": C.SAMPLE_RATE_HZ / C.SAMPLE_COUNT,
                "wave_max_points": MAX_WAVE_POINTS,
                "push_interval_ms": int(WAVE_PUSH_INTERVAL_S * 1000),
                # 诊断字段：区分「没连上」和「连上了但没数据」，也便于排查句柄泄漏
                "thread_alive": bool(getattr(self.monitor, "_thread", None)
                                     and self.monitor._thread.is_alive()),
                "transport_present": getattr(self.monitor, "_transport", None) is not None,
                "session_present": getattr(self.monitor, "_session", None) is not None,
            },
        }


def create_app(session_dir: pathlib.Path | str = "out/sessions",
               alert_rules=None) -> tuple[FastAPI, ServiceState]:
    state = ServiceState(pathlib.Path(session_dir), alert_rules)
    app = FastAPI(title="IoT Power CC 上位机", version="1.0")

    # ------------------------------------------------------------- helpers
    def control():
        from ...interface.control import ControlError, ControlService

        return ControlService, ControlError, ControlService(state.monitor)

    def fail(exc, code: str | None = None) -> JSONResponse:
        """统一错误体：{"ok":false,"error":...,"code":...}，调用方只看 code 即可分支。"""
        resolved = code or getattr(exc, "code", None)
        if not resolved:
            resolved = "not_found" if isinstance(exc, ValueError) else "error"
        return JSONResponse({"ok": False, "error": str(exc), "code": resolved},
                            status_code=400)

    # -------------------------------------------------------------- routes
    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/status")
    async def api_status() -> JSONResponse:
        return JSONResponse(state.status())

    @app.get("/api/sessions")
    async def api_sessions() -> JSONResponse:
        from ...interface.history import list_sessions

        runs = await asyncio.to_thread(list_sessions, state.session_dir)
        return JSONResponse({"sessions": [r.to_dict() for r in runs]})

    @app.post("/api/session/start")
    async def api_start(req: StartRequest) -> JSONResponse:
        try:
            _, ControlError, svc = control()
        except ImportError:
            # 控制模块还没就位时退化为直接调用 monitor
            state.config.session_name = req.name
            state.config.resume_last = False
            await asyncio.to_thread(state.monitor.start)
            snap = state.monitor.snapshot()
            return JSONResponse({"ok": True, "run": {"run_id": snap.get("run_id", ""),
                                                     "name": snap.get("run_name", "")}})
        try:
            result = await asyncio.to_thread(svc.start, req.name)
        except ControlError as exc:
            return fail(exc)
        # 会话名立刻落盘：ControlService 只改内存里的 meta，崩溃会丢名字
        run_id = (result.data or {}).get("run_id", "")
        if req.name and run_id:
            with contextlib.suppress(Exception):
                from ...interface.dataset_ops import rename_session

                await asyncio.to_thread(rename_session, state.session_dir, run_id, req.name)
        return JSONResponse(result.to_dict())

    @app.post("/api/session/stop")
    async def api_stop() -> JSONResponse:
        try:
            _, ControlError, svc = control()
        except ImportError:
            await asyncio.to_thread(state.monitor.stop)
            state._started = False
            return JSONResponse({"ok": True})
        try:
            result = await asyncio.to_thread(svc.stop)
            state._started = False
            return JSONResponse(result.to_dict())
        except ControlError as exc:
            return fail(exc)

    @app.post("/api/session/rename")
    async def api_rename(req: RenameRequest) -> JSONResponse:
        try:
            from ...interface.dataset_ops import rename_session

            meta = await asyncio.to_thread(rename_session, state.session_dir,
                                           req.run_id, req.name)
        except ValueError as exc:
            return fail(exc, "not_found")
        except Exception as exc:  # noqa: BLE001
            return fail(exc)
        return JSONResponse({"ok": True, "run_id": meta.run_id, "name": meta.name})

    @app.post("/api/session/export")
    async def api_export(req: ExportRequest) -> JSONResponse:
        try:
            from ...interface.dataset_ops import export_session

            path = await asyncio.to_thread(export_session, state.session_dir,
                                           req.run_id, req.out_dir)
        except ValueError as exc:
            return fail(exc, "not_found")
        except OSError as exc:
            return fail(exc, "export_failed")
        except Exception as exc:  # noqa: BLE001
            return fail(exc, "export_failed")
        return JSONResponse({"ok": True, "path": str(path)})

    @app.get("/api/analysis")
    async def api_analysis(run_id: str = "latest", battery_mah: float | None = None) -> JSONResponse:
        from ...interface.analyze import analyze_session, render_analysis_text
        from ...interface.history import list_sessions

        target = run_id
        if target in ("latest", "", "undefined"):
            runs = await asyncio.to_thread(list_sessions, state.session_dir)
            if not runs:
                raise HTTPException(404, "还没有任何会话")
            # latest 优先取「有数据」的最新会话：刚 start 就 stop 的空会话不该让分析 404
            with_data = [r for r in runs if r.rows > 0]
            if not with_data:
                raise HTTPException(404, "还没有任何包含采样数据的会话")
            target = with_data[0].run_id
        analysis = await asyncio.to_thread(analyze_session, state.session_dir, target, battery_mah)
        if analysis is None:
            raise HTTPException(404, f"会话 {target} 没有可分析的数据")
        payload = analysis.to_dict()
        payload["text"] = render_analysis_text(analysis)
        # 前端画累计曲线要分钟级数据（放在 report 里，不重复造结构）
        payload["per_minute"] = analysis.report.per_minute
        return JSONResponse(payload)

    @app.get("/api/compare")
    async def api_compare(run_a: str, run_b: str, battery_mah: float | None = None) -> JSONResponse:
        from ...interface.compare import compare_sessions, render_comparison_markdown

        try:
            result = await asyncio.to_thread(compare_sessions, state.session_dir,
                                             run_a, run_b, battery_mah)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return JSONResponse({
            "text": render_comparison_markdown(result),
            "overall": result.overall,
            "summary": result.summary,
            "metrics": [
                {"name": m.name, "label": m.label, "unit": m.unit, "base": m.base,
                 "other": m.other, "delta_pct": m.delta_pct, "verdict": m.verdict}
                for m in result.metrics
            ],
        })

    # ------------------------------------------------------------------ ws
    @app.websocket("/ws")
    async def ws_feed(websocket: WebSocket) -> None:
        await websocket.accept()
        window_s = 1.0
        last_status = 0.0
        try:
            while True:
                with contextlib.suppress(Exception):
                    msg = await asyncio.wait_for(websocket.receive_json(), timeout=0.02)
                    if isinstance(msg, dict):
                        window_s = float(msg.get("window_s", window_s))
                voltage, current = state.monitor.window(window_s)
                payload: dict[str, Any] = {
                    "type": "wave",
                    "ts": round(time.time(), 3),
                    "window_s": window_s,
                    "samples": int(voltage.size),
                    "sample_rate": C.SAMPLE_RATE_HZ,
                    "push_interval_ms": int(WAVE_PUSH_INTERVAL_S * 1000),
                }
                payload.update(_downsample(voltage, current, MAX_WAVE_POINTS))
                # 轻量 stats：前端每帧都能更新 KPI，不必等 1 Hz status
                snap = state.monitor.snapshot()
                payload["stats"] = {
                    "energy_wh": snap.get("energy_wh", 0.0),
                    "elapsed_s": snap.get("elapsed_s", 0.0),
                    "average_power_w": snap.get("average_power_w", 0.0),
                    "v_last": snap.get("v_last", 0.0),
                    "i_last": snap.get("i_last", 0.0),
                    "p_last": snap.get("p_last", 0.0),
                    "sample_rate_hz": snap.get("sample_rate_hz", 0.0),
                    "samples_per_second": state._samples_per_second(),
                    "dropped_packets": snap.get("dropped_packets", 0),
                    "journal_rows": snap.get("journal_rows", 0),
                    "run_id": snap.get("run_id", ""),
                }
                await websocket.send_json(payload)
                now = time.time()
                if now - last_status >= 1.0:
                    last_status = now
                    await websocket.send_json({"type": "status", **state.status()})
                await asyncio.sleep(WAVE_PUSH_INTERVAL_S)
        except (WebSocketDisconnect, RuntimeError):
            return

    app.state.service = state
    return app, state


def run(host: str = "127.0.0.1", port: int = 8767,
        session_dir: pathlib.Path | str = "out/sessions") -> None:
    import uvicorn

    app, state = create_app(session_dir)
    state.ensure_started()
    try:
        uvicorn.run(app, host=host, port=port, log_level="warning")
    finally:
        state.shutdown()


if __name__ == "__main__":
    run()