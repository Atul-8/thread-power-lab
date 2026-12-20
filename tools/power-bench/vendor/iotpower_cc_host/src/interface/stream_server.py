"""Local stream server: lets other processes consume the same acquisition (read-only).

One producer (the process that owns the USB device) → many consumers over loopback
NDJSON: GUI viewer, CLI ``--watch``, a browser via a tiny proxy, or a user script.

Each client has its own bounded outbound queue.  A slow/stuck client loses its **own**
messages (counted, and reported in the status line) and never slows the producer or the
other viewers — the same "one feed, many readers" model as a web server's worker pool.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections import deque
from typing import Any, Callable

import numpy as np

from .hub import DataHub, SamplePacket, Subscription

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8766
MAX_WAVE_POINTS = 600
WAVE_INTERVAL_S = 0.1
STATUS_INTERVAL_S = 1.0


def _downsample(voltage: np.ndarray, current: np.ndarray, max_points: int) -> dict[str, list]:
    """Min/max envelope + centre line, so spikes survive transport as well."""
    n = voltage.size
    if n == 0:
        return {"v": [], "i": [], "v_lo": [], "v_hi": [], "i_lo": [], "i_hi": []}
    if n <= max_points:
        return {
            "v": voltage.tolist(), "i": current.tolist(),
            "v_lo": voltage.tolist(), "v_hi": voltage.tolist(),
            "i_lo": current.tolist(), "i_hi": current.tolist(),
        }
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
    }


class _Client:
    __slots__ = ("sock", "queue", "dropped", "sent")

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.queue: deque[str] = deque(maxlen=32)  # ~3 s of waves; older is useless anyway
        self.dropped = 0
        self.sent = 0

    def offer(self, line: str) -> None:
        if len(self.queue) == self.queue.maxlen:
            self.dropped += 1
        self.queue.append(line)


class StreamServer:
    """Broadcast hub data to any number of loopback clients."""

    def __init__(self, hub: DataHub, status_provider: Callable[[], dict[str, Any]] | None = None,
                 host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 window_s: float = 1.0) -> None:
        self.hub = hub
        self.status_provider = status_provider
        self.host, self.port = host, port
        self.window_s = window_s
        self._server: socket.socket | None = None
        self._clients: list[_Client] = []
        self._clients_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._buffer: deque[SamplePacket] = deque()
        self._buffer_samples = 0
        self._buffer_limit = 20_000  # 2 s at 10 kHz
        self._sub: Subscription | None = None
        self.last_wave_at = 0.0
        self.waves_sent = 0
        self._extra: Callable[[], dict[str, Any]] | None = None

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((self.host, self.port))
        server.listen(8)
        server.settimeout(0.5)
        self._server = server
        self._sub = self.hub.subscribe("stream", maxsize=64)
        for target, name in ((self._accept_loop, "stream-accept"), (self._broadcast_loop, "stream-broadcast")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
        self.hub.unsubscribe("stream")
        with self._clients_lock:
            for client in self._clients:
                try:
                    client.sock.close()
                except OSError:
                    pass
            self._clients.clear()

    @property
    def client_count(self) -> int:
        with self._clients_lock:
            return len(self._clients)

    # ---------------------------------------------------------------- accept
    def _accept_loop(self) -> None:
        assert self._server is not None
        while not self._stop.is_set():
            try:
                conn, _addr = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(5.0)
            client = _Client(conn)
            hello = {
                "type": "hello", "version": 1, "sample_rate": 10_000,
                "wave_points": MAX_WAVE_POINTS, "wave_interval_s": WAVE_INTERVAL_S,
            }
            client.offer(json.dumps(hello))
            with self._clients_lock:
                self._clients.append(client)
            threading.Thread(target=self._client_writer, args=(client,), daemon=True).start()

    def _client_writer(self, client: _Client) -> None:
        while not self._stop.is_set():
            if not client.queue:
                time.sleep(0.01)
                continue
            line = client.queue.popleft()
            try:
                client.sock.sendall((line + "\n").encode("utf-8"))
                client.sent += 1
            except OSError:
                break
        with self._clients_lock:
            if client in self._clients:
                self._clients.remove(client)
        try:
            client.sock.close()
        except OSError:
            pass

    # ------------------------------------------------------------- broadcast
    def _ingest(self) -> None:
        if self._sub is None:
            return
        for kind, payload in self._sub.drain():
            if kind == "sample" and isinstance(payload, SamplePacket):
                self._buffer.append(payload)
                self._buffer_samples += payload.count
                while self._buffer_samples > self._buffer_limit and self._buffer:
                    old = self._buffer.popleft()
                    self._buffer_samples -= old.count

    def _broadcast(self, payload: dict[str, Any]) -> None:
        line = json.dumps(payload, separators=(",", ":"))
        with self._clients_lock:
            clients = list(self._clients)
        for client in clients:
            client.offer(line)

    def _broadcast_loop(self) -> None:
        last_status = 0.0
        while not self._stop.is_set():
            self._ingest()
            now = time.time()
            if now - self.last_wave_at >= WAVE_INTERVAL_S:
                self.last_wave_at = now
                if self._buffer:
                    voltage = np.concatenate([p.voltage for p in self._buffer])
                    current = np.concatenate([p.current for p in self._buffer])
                    payload = {"type": "wave", "ts": round(now, 3),
                               "dt": 1.0 / 10_000, "samples": int(voltage.size)}
                    payload.update(_downsample(voltage, current, MAX_WAVE_POINTS))
                    self._broadcast(payload)
                    self.waves_sent += 1
            if now - last_status >= STATUS_INTERVAL_S:
                last_status = now
                status: dict[str, Any] = {"ts": round(now, 3), "hub": self.hub.stats()}
                if self.status_provider is not None:
                    try:
                        status["monitor"] = self.status_provider()
                    except Exception as exc:  # noqa: BLE001 - never kill the broadcaster
                        status["monitor_error"] = str(exc)
                with self._clients_lock:
                    status["clients"] = len(self._clients)
                self._broadcast({"type": "status", **status})
            time.sleep(0.01)


class StreamClient:
    """Consumer side: connect to a producer's stream and iterate messages."""

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = 5.0) -> None:
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buffer = b""

    def messages(self):
        while True:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                return
            self._buffer += chunk
            while b"\n" in self._buffer:
                line, self._buffer = self._buffer.split(b"\n", 1)
                if line.strip():
                    yield json.loads(line)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def stream_available(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
