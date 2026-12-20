"""Local web UI for the IoT Power CC (FastAPI + WebSocket).

Run:  python -m src.presentation.web.app   (or ``run.bat``)
Then: open http://127.0.0.1:8765

The server owns exactly one device connection; the browser drives it through
POST /api/* and receives waveform packets over /ws.  Presentation layer only talks to
``interface.service.PowerMeter`` (never to core directly).
"""

from __future__ import annotations

import asyncio
import contextlib
import pathlib
from typing import Any

import numpy as np
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from ...interface.service import DeviceBusy, DeviceError, DeviceNotFound, PowerMeter, list_devices
from ...shared import constants as C

STATIC_DIR = pathlib.Path(__file__).parent / "static"

app = FastAPI(title="IoT Power CC 上位机", version="0.1.0")
_meter: PowerMeter | None = None
_lock = asyncio.Lock()


# --------------------------------------------------------------------- helpers
def meter() -> PowerMeter:
    if _meter is None:
        raise HTTPException(status_code=409, detail="设备未连接")
    return _meter


def downsample(voltage: np.ndarray, current: np.ndarray, max_points: int) -> dict[str, Any]:
    """Reduce a window to at most ``max_points`` buckets, keeping per-bucket extremes.

    Peak preservation matters for current traces: a 200 µs spike must not disappear
    just because the UI redraws 10 times a second.
    """
    n = voltage.size
    if n == 0:
        return {"t": [], "v": [], "i": [], "v_lo": [], "v_hi": [], "i_lo": [], "i_hi": []}
    if n <= max_points:
        return {
            "t": np.arange(n, dtype=np.float64).tolist(),
            "v": voltage.tolist(),
            "i": current.tolist(),
            "v_lo": voltage.tolist(),
            "v_hi": voltage.tolist(),
            "i_lo": current.tolist(),
            "i_hi": current.tolist(),
        }
    buckets = min(max_points, n)
    edges = np.linspace(0, n, buckets + 1).astype(int)
    v_lo = np.array([voltage[a:b].min() for a, b in zip(edges[:-1], edges[1:])])
    v_hi = np.array([voltage[a:b].max() for a, b in zip(edges[:-1], edges[1:])])
    i_lo = np.array([current[a:b].min() for a, b in zip(edges[:-1], edges[1:])])
    i_hi = np.array([current[a:b].max() for a, b in zip(edges[:-1], edges[1:])])
    centers = (edges[:-1] + edges[1:]) / 2.0
    return {
        "t": (centers / C.SAMPLE_RATE_HZ).tolist(),
        "v": ((v_lo + v_hi) / 2).tolist(),
        "i": ((i_lo + i_hi) / 2).tolist(),
        "v_lo": v_lo.tolist(),
        "v_hi": v_hi.tolist(),
        "i_lo": i_lo.tolist(),
        "i_hi": i_hi.tolist(),
    }


class RecordRequest(BaseModel):
    path: str = "out/record.csv"
    decimate: int = 10


# ---------------------------------------------------------------------- routes
@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/devices")
async def api_devices() -> JSONResponse:
    return JSONResponse({"devices": list_devices(), "connected": _meter is not None})


@app.post("/api/connect")
async def api_connect() -> JSONResponse:
    global _meter
    async with _lock:
        if _meter is not None:
            return JSONResponse({"ok": True, "info": _meter.info.to_dict() if _meter.info else None})
        candidate = PowerMeter()
        try:
            info = await asyncio.to_thread(candidate.connect)
        except (DeviceNotFound, DeviceBusy, DeviceError) as exc:
            if isinstance(exc, DeviceBusy):
                return JSONResponse(
                    {"ok": False, "error": "设备被占用", "detail": str(exc), "holders": exc.holders},
                    status_code=409,
                )
            return JSONResponse({"ok": False, "error": "连接失败", "detail": str(exc)}, status_code=400)
        _meter = candidate
        try:
            await asyncio.to_thread(_meter.start)
        except Exception as exc:  # noqa: BLE001
            _meter.close()
            _meter = None
            return JSONResponse({"ok": False, "error": "启动采集失败", "detail": str(exc)}, status_code=400)
        return JSONResponse({"ok": True, "info": info.to_dict()})


@app.post("/api/disconnect")
async def api_disconnect() -> JSONResponse:
    global _meter
    async with _lock:
        if _meter is not None:
            await asyncio.to_thread(_meter.close)
            _meter = None
    return JSONResponse({"ok": True})


@app.post("/api/record/start")
async def api_record_start(req: RecordRequest) -> JSONResponse:
    m = meter()
    try:
        path = await asyncio.to_thread(m.start_recording, req.path, req.decimate)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse({"ok": True, "path": str(path)})


@app.post("/api/record/stop")
async def api_record_stop() -> JSONResponse:
    m = meter()
    rows = await asyncio.to_thread(m.stop_recording)
    return JSONResponse({"ok": True, "rows": rows})


@app.get("/api/status")
async def api_status() -> JSONResponse:
    if _meter is None:
        return JSONResponse({"connected": False})
    return JSONResponse({
        "connected": True,
        "info": _meter.info.to_dict() if _meter.info else None,
        "stats": _meter.snapshot(),
        "recording_rows": _meter.recording_rows,
    })


@app.websocket("/ws")
async def ws_stream(websocket: WebSocket) -> None:
    await websocket.accept()
    window_s = 1.0
    max_points = 1200
    try:
        while True:
            # the browser may push {"window_s":x,"max_points":y} commands
            with contextlib.suppress(Exception):
                msg = await asyncio.wait_for(websocket.receive_json(), timeout=0.1)
                if isinstance(msg, dict):
                    window_s = float(msg.get("window_s", window_s))
                    max_points = int(msg.get("max_points", max_points))
            if _meter is None:
                await websocket.send_json({"connected": False})
                await asyncio.sleep(0.3)
                continue
            voltage, current = _meter.window(window_s)
            payload = {"connected": True, "stats": _meter.snapshot(),
                       "window_s": window_s, "sample_rate": C.SAMPLE_RATE_HZ}
            payload.update(downsample(voltage, current, max_points))
            await websocket.send_json(payload)
            await asyncio.sleep(0.1)
    except (WebSocketDisconnect, RuntimeError):
        return


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="info")


if __name__ == "__main__":
    main()
