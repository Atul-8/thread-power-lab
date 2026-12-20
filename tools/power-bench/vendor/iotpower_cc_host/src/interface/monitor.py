"""Long-run monitor: one measurement = one session directory.

Lifecycle (this is the answer to "when does it start / end")
-----------------------------------------------------------
* **start**: the process opens a run immediately (manual), or — if ``auto_start_ma`` is set —
  when the load current stays above that threshold for ``auto_start_hold_s``.
* **end**: explicitly (GUI button / Ctrl+C / ``--seconds``), automatically when the load
  current stays below ``auto_stop_ma`` for ``auto_stop_hold_s`` (device went to sleep or was
  unplugged), or as ``device_lost`` if the device stays unreachable for ``give_up_s``.
* **resume**: if the newest session was not closed cleanly, the next process continues that
  same run (append-only journal, checkpoint restored) instead of starting a new one.

Everything lands in ``out/sessions/<run_id>/`` (see :mod:`src.core.sessions`).
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable

import numpy as np

from ..core.aggregate import SecondAggregator, SecondBucket
from ..core.energy import EnergyAccumulator
from ..core.journal import DailyCsvJournal
from ..core.session import AcquisitionSession
from ..core.sessions import SessionMeta, SessionStore
from ..shared import constants as C
from .hub import BucketPacket, DataHub, SamplePacket, StatusPacket
from .stream_server import DEFAULT_PORT, StreamServer
from .usb_transport import DeviceBusy, DeviceError, UsbTransport


@dataclass
class MonitorConfig:
    # where sessions live; each run gets its own sub-directory
    session_dir: pathlib.Path = field(default_factory=lambda: pathlib.Path("out") / "sessions")
    session_name: str = ""
    resume_last: bool = True
    # False = 服务启动后先「只听不录」：采集线程连上设备，但不建会话；
    # 等显式 start（ControlService.start / begin_run）才开新会话。
    # 控制面必须用 False，否则服务一起来就有一个会话，第一次 ctl start 会 already_running。
    open_run_on_start: bool = True

    # automatic start/stop (None = disabled, i.e. manual control)
    auto_start_ma: float | None = None
    auto_start_hold_s: float = 3.0
    auto_stop_ma: float | None = None
    auto_stop_hold_s: float = 10.0

    # raw samples per archived row: 1000 = 10 Hz (default), 100 = 10 ms buckets (100 Hz).
    # The env var IOTPOWER_BUCKET_SAMPLES wins over this field (see resolve_bucket_samples).
    bucket_samples: int | None = None

    checkpoint_interval_s: float = 10.0
    reconnect_delay_s: float = 2.0
    max_reconnect_delay_s: float = 30.0
    stale_timeout_s: float = 5.0
    give_up_s: float = 600.0  # device gone this long while a run is open -> close as device_lost
    battery_mah: float | None = None

    serve_stream: bool = False
    stream_port: int = DEFAULT_PORT


class MonitorAlreadyRunning(RuntimeError):
    """Another process already owns this session directory."""


DEFAULT_BUCKET_SAMPLES = C.SAMPLE_RATE_HZ // 10


def resolve_bucket_samples(config: MonitorConfig | None = None) -> int:
    """Samples per archived row: env var first, then the config field, then 1000 (10 Hz)."""
    raw = os.environ.get("IOTPOWER_BUCKET_SAMPLES", "").strip()
    value: int | None = None
    if raw:
        try:
            value = int(raw)
        except ValueError:
            raise ValueError(f"IOTPOWER_BUCKET_SAMPLES={raw!r} is not an integer") from None
    elif config is not None and config.bucket_samples is not None:
        value = int(config.bucket_samples)
    if value is None:
        return DEFAULT_BUCKET_SAMPLES
    if value <= 0:
        raise ValueError(f"samples per bucket must be positive, got {value}")
    return value


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                                 capture_output=True, text=True, timeout=5).stdout
            return str(pid) in out
        os.kill(pid, 0)
        return True
    except Exception:  # noqa: BLE001
        return False


def producer_pid(session_dir: pathlib.Path) -> int | None:
    """Pid holding the monitor lock for this session directory, if alive."""
    lock = pathlib.Path(session_dir) / ".monitor.lock"
    if not lock.exists():
        return None
    try:
        pid = int(lock.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        return None
    return pid if pid and _pid_alive(pid) else None


class LongRunMonitor:
    """Transport + session + energy + journal + watchdog + fan-out."""

    def __init__(self, config: MonitorConfig | None = None) -> None:
        self.config = config or MonitorConfig()
        self.store = SessionStore(self.config.session_dir)
        self._lock_path = self.config.session_dir / ".monitor.lock"
        self.run: SessionMeta | None = None
        self.resumed = False
        self.accumulator = EnergyAccumulator()
        self.journal: DailyCsvJournal | None = None
        self.samples_per_bucket = resolve_bucket_samples(self.config)
        self.aggregator = SecondAggregator(self._on_bucket,
                                          samples_per_bucket=self.samples_per_bucket)
        self.hub = DataHub()
        self.stream: StreamServer | None = None

        self._transport: UsbTransport | None = None
        self._session: AcquisitionSession | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_error: str = ""
        self._on_bucket_cb = None
        self._finished = threading.Event()
        # samples already written to the journal: the bucket timestamp is the meter's own
        # sample clock (10 ms buckets inside one 80 ms USB frame would otherwise share the
        # frame's wall clock and repeat the same elapsed_s / time value 8 times).
        self._bucket_samples = 0
        self._start_since: float | None = None
        self._stop_since: float | None = None
        self._lost_since: float | None = None
        self.connected = False

    # ------------------------------------------------------------------ lifecycle
    def _acquire_lock(self) -> None:
        if self._lock_path.exists():
            try:
                other = int(self._lock_path.read_text(encoding="utf-8").strip() or 0)
            except (OSError, ValueError):
                other = 0
            if other and other != os.getpid() and _pid_alive(other):
                raise MonitorAlreadyRunning(
                    f"已有监测进程在运行（pid {other}，目录 {self.config.session_dir}）。"
                    "请先关闭它，或换一个 --session-dir。"
                )
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path.write_text(str(os.getpid()), encoding="utf-8")

    def _release_lock(self) -> None:
        try:
            if self._lock_path.exists() and self._lock_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                self._lock_path.unlink()
        except OSError:
            pass

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._acquire_lock()
        if self.config.auto_start_ma is None and self.config.open_run_on_start:
            self._open_run(resume=self.config.resume_last)
        if self.config.serve_stream and self.stream is None:
            self.stream = StreamServer(self.hub, status_provider=self.snapshot,
                                       port=self.config.stream_port)
            self.stream.start()
        self._stop.clear()
        self._thread = threading.Thread(target=self._watchdog, name="iotpower-monitor", daemon=True)
        self._thread.start()

    def stop(self, reason: str = "manual") -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=8)
        # 二次收尾：看门狗可能在 join 超时之后才完成 _connect，把新句柄挂上来。
        # 这里循环关两轮，确保一定释放，否则下一条 start 会 Access denied（自己锁死自己）。
        for _ in range(2):
            with self._lock:
                transport = self._transport
                session = self._session
                self._transport = None
                self._session = None
                self.connected = False
            if transport is None and session is None:
                break
            if session is not None:
                session.stop()
            if transport is not None:
                transport.close()
            time.sleep(0.2)
        self._close_run(reason)
        if self.stream is not None:
            self.stream.stop()
            self.stream = None
        self._release_lock()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    @property
    def finished(self) -> bool:
        """True when an automatic stop ended the run (process may exit)."""
        return self._finished.is_set()

    # ---------------------------------------------------------------- sessions
    def _open_run(self, resume: bool = False) -> SessionMeta:
        if resume:
            latest = self.store.latest()
            if latest is not None and latest.running:
                meta = latest
                meta.resumed_at.append(time.time())
                self.store.save(meta)
                self.store.log_event(meta.run_id, "resume")
                restored = EnergyAccumulator.load(self.store.checkpoint_for(meta.run_id))
                self.accumulator = restored or EnergyAccumulator()
                self._bucket_samples = int(self.accumulator.totals.samples)
                self.resumed = restored is not None
                self.run = meta
                self.journal = DailyCsvJournal(self.store.journal_dir_for(meta.run_id),
                                               prefix="samples")
                return meta
        meta = self.store.create(self.config.session_name)
        self.store.log_event(meta.run_id, "start", auto=self.config.auto_start_ma is not None)
        self.accumulator = EnergyAccumulator()
        self._bucket_samples = 0
        self.resumed = False
        self.run = meta
        self.journal = DailyCsvJournal(self.store.journal_dir_for(meta.run_id), prefix="samples")
        return meta

    def _close_run(self, reason: str) -> None:
        meta = self.run
        if meta is None:
            return
        if meta.ended_at is None:            # auto-stop already closed it -> keep that reason
            meta.ended_at = time.time()
            meta.end_reason = reason
        meta.totals = self.accumulator.totals.to_dict()
        self.store.save(meta)
        self.store.log_event(meta.run_id, "end", reason=meta.end_reason, totals=meta.totals)
        if self.journal is not None:
            partial = self.aggregator.flush_partial()   # don't lose the last (incomplete) second
            if partial is not None:
                self._on_bucket(partial)
            self.journal.close()
            self.journal = None
        self.run = meta

    def begin_run(self) -> SessionMeta:
        """Manual "start a new measurement" (closes the current one first)."""
        if self.run is not None:
            self._close_run("restart")
        with self._lock:
            return self._open_run(resume=False)

    def end_run(self, reason: str = "manual") -> None:
        self._close_run(reason)

    def checkpoint_now(self) -> None:
        if self.run is not None:
            self.accumulator.save(self.store.checkpoint_for(self.run.run_id))

    def reset_totals(self) -> None:
        """Start a brand-new measurement (new run directory)."""
        self.begin_run()

    # ------------------------------------------------------------- watchdog
    def _watchdog(self) -> None:
        delay = self.config.reconnect_delay_s
        last_checkpoint = time.time()
        last_status = 0.0
        while not self._stop.is_set():
            now = time.time()
            if self.run is not None and now - last_checkpoint >= self.config.checkpoint_interval_s:
                self.checkpoint_now()
                last_checkpoint = now
            if now - last_status >= 1.0:
                last_status = now
                self.hub.publish("status", StatusPacket(self.snapshot()))
                self._evaluate_triggers(now)

            if self._session is not None and self._session.running:
                if self._session.stale_seconds > self.config.stale_timeout_s:
                    self._last_error = f"数据流停滞 {self._session.stale_seconds:.0f}s"
                    self._session.stop()
                    continue
                self._lost_since = None
                time.sleep(1.0)
                continue

            # (re)connect
            if self._session is not None:
                with self._lock:
                    self._session.stop()
                    self._session = None
                if self._transport is not None:
                    self._transport.close()
                    self._transport = None
                self.connected = False
                if self._stop.is_set():
                    break
                self._lost_since = self._lost_since or time.time()
                if self.run is not None and time.time() - self._lost_since > self.config.give_up_s:
                    self._close_run("device_lost")
                    self._finished.set()
                    break
                time.sleep(delay)
                delay = min(delay * 2, self.config.max_reconnect_delay_s)
            try:
                self._connect()
                delay = self.config.reconnect_delay_s
                self._lost_since = None
            except (DeviceBusy, DeviceError) as exc:
                self._last_error = str(exc).splitlines()[0]
                time.sleep(delay)
                delay = min(delay * 2, self.config.max_reconnect_delay_s)
            except Exception as exc:  # noqa: BLE001 - never let the daemon die
                self._last_error = f"{type(exc).__name__}: {exc}"
                time.sleep(delay)
                delay = min(delay * 2, self.config.max_reconnect_delay_s)

    def _current_ma(self) -> float | None:
        if self._session is None:
            return None
        snap = self._session.snapshot()
        if not snap.get("frames"):
            return None
        return float(snap.get("i_last", 0.0)) * 1000.0

    def _evaluate_triggers(self, now: float) -> None:
        ma = self._current_ma()
        if self.run is None:
            if self.config.auto_start_ma is not None and ma is not None and ma >= self.config.auto_start_ma:
                self._start_since = self._start_since or now
                if now - self._start_since >= self.config.auto_start_hold_s:
                    with self._lock:
                        self._open_run(resume=False)
                    self._start_since = None
            else:
                self._start_since = None
            return

        if self.config.auto_stop_ma is not None and ma is not None and ma < self.config.auto_stop_ma:
            self._stop_since = self._stop_since or now
            if now - self._stop_since >= self.config.auto_stop_hold_s:
                self._close_run("auto_stop")
                self._stop_since = None
                if self.config.auto_start_ma is None:
                    self._finished.set()
        else:
            self._stop_since = None

    def _connect(self) -> None:
        transport = UsbTransport()
        try:
            transport.open()
            calibration = transport.handshake()
            try:
                version = transport.read_version()
            except Exception:  # noqa: BLE001 - optional information
                version = ""
            session = AcquisitionSession(transport, calibration)
            session.add_listener(self._on_frame)
        except BaseException:
            # 任何一步失败都必须关掉句柄：否则本进程会把自己锁成
            # 「设备被其它程序独占」，后续每次 start 都失败（实测踩过）。
            transport.close()
            raise

        # 竞态防护：stop() 可能在我打开设备的这几百毫秒里被调用并已经返回。
        # 若此时仍把句柄挂在 self 上，就再也没人关它 —— 本进程会把自己锁死成
        # “设备被其它程序独占”（Access denied）。所以先查停止标志，必要时自己关掉。
        with self._lock:
            if self._stop.is_set():
                session.stop()
                transport.close()
                return
            self._transport = transport
            self._session = session
            self.connected = True
            self._last_error = ""
        session.start()
        if self.run is not None and not self.run.device:
            self.run.device = transport.name
            self.run.firmware = version
            self.run.calibration = calibration.to_dict()
            self.store.save(self.run)

    # ---------------------------------------------------------------- data
    def _on_frame(self, t_start: float, voltage: np.ndarray, current: np.ndarray) -> None:
        index = self.accumulator.totals.samples
        self.accumulator.add(voltage, current)
        self.aggregator.feed(voltage, current)
        self.hub.publish("sample", SamplePacket(t_start=t_start, sample_index=index,
                                                voltage=voltage, current=current))

    def _on_bucket(self, bucket: SecondBucket) -> None:
        totals = self.accumulator.totals
        journal = self.journal
        self._bucket_samples += bucket.samples
        elapsed = self._bucket_samples / C.SAMPLE_RATE_HZ
        bucket = replace(bucket, t_end=totals.started_at + elapsed)
        if journal is not None:
            journal.write(bucket, elapsed_s=elapsed, total_mwh=totals.energy_mwh)
        self.hub.publish("bucket", BucketPacket(
            t_end=bucket.t_end, v_avg=bucket.v_avg, v_min=bucket.v_min, v_max=bucket.v_max,
            i_avg=bucket.i_avg, i_min=bucket.i_min, i_max=bucket.i_max,
            p_avg=bucket.p_avg, p_max=bucket.p_max, energy_j=bucket.energy_j,
            total_j=totals.energy_j,
        ))
        if self._on_bucket_cb:
            try:
                self._on_bucket_cb(bucket)
            except Exception:  # noqa: BLE001
                pass

    def on_bucket(self, callback: Callable[[SecondBucket], None]) -> None:
        self._on_bucket_cb = callback

    # ------------------------------------------------------------- reading
    def window(self, seconds: float) -> tuple[np.ndarray, np.ndarray]:
        session = self._session
        if session is None:
            empty = np.empty(0, dtype=np.float32)
            return empty, empty
        return session.window(seconds)

    def snapshot(self) -> dict[str, Any]:
        totals = self.accumulator.totals.to_dict()
        session_stats = self._session.snapshot() if self._session else {}
        run = self.run
        totals.update({
            "connected": self.connected,
            "session_running": bool(self._session and self._session.running),
            "sample_rate_hz": session_stats.get("sample_rate_hz", 0.0),
            "archive_hz": C.SAMPLE_RATE_HZ / self.samples_per_bucket,
            "bucket_samples": self.samples_per_bucket,
            "dropped_packets": session_stats.get("dropped_packets", 0),
            "desync_bytes": session_stats.get("desync_bytes", 0),
            "v_last": session_stats.get("v_last", 0.0),
            "i_last": session_stats.get("i_last", 0.0),
            "p_last": session_stats.get("p_last", 0.0),
            "frames": session_stats.get("frames", 0),
            "journal_path": str(self.journal.path) if self.journal and self.journal.path else "",
            "journal_rows": self.journal.rows if self.journal else 0,
            "last_error": self._last_error,
            "resumed": self.resumed,
            "run_id": run.run_id if run else "",
            "run_name": run.name if run else "",
            "run_dir": str(self.store.dir_for(run.run_id)) if run else "",
            "run_started_at": run.started_at if run else 0.0,
            "run_end_reason": run.end_reason if run else "",
            "checkpoint": str(self.store.checkpoint_for(run.run_id)) if run else "",
            "stream_port": self.config.stream_port if self.stream else 0,
            "hub": self.hub.stats(),
            "finished": self.finished,
            "auto_start_ma": self.config.auto_start_ma,
            "auto_stop_ma": self.config.auto_stop_ma,
        })
        return totals
