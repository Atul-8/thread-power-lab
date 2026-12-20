"""History of measurements: list sessions (with live totals for the running one) and
generate a report for any run. Presentation layers use this instead of touching core."""

from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field
from typing import Any

from ..core.report import Report, build_report, render_markdown, write_per_minute_csv
from ..core.sessions import SessionStore

RUNNING = "进行中"
INTERRUPTED = "interrupted"
# 进程被强杀后 meta.json 仍写着"未结束"，靠断点文件的鲜度判断它其实已经死了
STALE_AFTER_S = 30.0


@dataclass
class SessionSummary:
    run_id: str
    name: str
    started_at: float
    ended_at: float | None
    duration_s: float
    energy_mwh: float
    end_reason: str
    rows: int
    path: pathlib.Path
    device: str = ""
    firmware: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def running(self) -> bool:
        return self.ended_at is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "name": self.name, "started_at": self.started_at,
            "ended_at": self.ended_at, "duration_s": self.duration_s,
            "energy_mwh": self.energy_mwh, "end_reason": self.end_reason,
            "rows": self.rows, "path": str(self.path),
            "device": self.device, "firmware": self.firmware,
        }


def _live_energy_mwh(directory: pathlib.Path) -> float | None:
    """For a run still in progress, the checkpoint holds the authoritative total."""
    checkpoint = directory / "checkpoint.json"
    if not checkpoint.exists():
        return None
    try:
        raw = json.loads(checkpoint.read_text(encoding="utf-8"))["raw"]
        return float(raw["energy_j"]) / 3.6
    except (OSError, KeyError, ValueError, TypeError, json.JSONDecodeError):
        return None


def _checkpoint_state(directory: pathlib.Path) -> tuple[float | None, bool | None]:
    """Return (last_sample_at, still_fresh).

    A run whose checkpoint has not been touched for ``STALE_AFTER_S`` is not running any
    more — the writer died (killed process, power loss) without closing its meta.  Showing
    it as "进行中" forever would lie to both the UI and automation scripts.
    """
    checkpoint = directory / "checkpoint.json"
    if not checkpoint.exists():
        return None, None
    try:
        mtime = checkpoint.stat().st_mtime
        payload = json.loads(checkpoint.read_text(encoding="utf-8"))
        last = float(payload.get("raw", {}).get("last_sample_at", 0.0)) or None
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None, False
    import time as _time

    return last, (_time.time() - mtime) < STALE_AFTER_S


def _row_count(directory: pathlib.Path) -> int:
    total = 0
    for csv_path in directory.glob("samples-*.csv"):
        try:
            with csv_path.open(encoding="utf-8") as fh:
                total += max(0, sum(1 for _ in fh) - 1)
        except OSError:
            continue
    return total


def list_sessions(session_dir: str | pathlib.Path = "out/sessions") -> list[SessionSummary]:
    """Newest first; a running session reports its live energy (from the checkpoint)."""
    store = SessionStore(session_dir)
    summaries: list[SessionSummary] = []
    for meta in store.list():
        directory = store.dir_for(meta.run_id)
        live = _live_energy_mwh(directory) if meta.running else None
        energy = live if live is not None else float((meta.totals or {}).get("energy_mwh", 0.0))

        reason = meta.end_reason or ""
        duration = meta.duration_s
        ended = meta.ended_at
        if meta.running:
            last_sample, fresh = _checkpoint_state(directory)
            if fresh is False:
                # 写者已死但 meta 未结账：按最后一次采样时间定格，标为 interrupted
                reason = INTERRUPTED
                ended = last_sample or meta.started_at
                duration = max(0.0, (ended - meta.started_at))
            else:
                reason = RUNNING

        summaries.append(SessionSummary(
            run_id=meta.run_id,
            name=meta.name,
            started_at=meta.started_at,
            ended_at=ended,
            duration_s=duration,
            energy_mwh=energy,
            end_reason=reason,
            rows=_row_count(directory),
            path=directory,
            device=meta.device,
            firmware=meta.firmware,
        ))
    return summaries


def merged_samples(session_dir: str | pathlib.Path, run_id: str) -> pathlib.Path | None:
    """Return one CSV for the run; multi-day runs are glued into ``samples-all.csv``."""
    directory = SessionStore(session_dir).dir_for(run_id)
    files = sorted(directory.glob("samples-*.csv"))
    files = [f for f in files if f.name != "samples-all.csv"]
    if not files:
        return None
    if len(files) == 1:
        return files[0]
    merged = directory / "samples-all.csv"
    with merged.open("w", encoding="utf-8") as out:
        for idx, part in enumerate(files):
            lines = part.read_text(encoding="utf-8").splitlines()
            out.write("\n".join(lines if idx == 0 else lines[1:]) + "\n")
    return merged


def make_report(session_dir: str | pathlib.Path, run_id: str,
                battery_mah: float | None = None) -> dict[str, Any] | None:
    """Build ``report.md`` + ``report-per-minute.csv`` next to the session data."""
    store = SessionStore(session_dir)
    meta = store.load(run_id)
    csv_path = merged_samples(session_dir, run_id)
    if meta is None or csv_path is None:
        return None
    report: Report = build_report(csv_path, battery_mah=battery_mah)
    directory = store.dir_for(run_id)
    md_path = directory / "report.md"
    md_path.write_text(render_markdown(report, title=f"功耗测量报告 · {meta.name}（{run_id}）"),
                       encoding="utf-8")
    csv_out = write_per_minute_csv(report, directory / "report-per-minute.csv")
    return {"md": md_path, "csv": csv_out, "report": report, "meta": meta}
