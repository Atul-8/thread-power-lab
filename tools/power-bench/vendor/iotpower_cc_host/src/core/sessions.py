"""Measurement sessions: one directory per run, so "a measurement" is a first-class thing.

Layout::

    out/sessions/20261206-043500-a1b2/
        meta.json                 # 谁、何时开始/结束、为什么结束、设备与标定、汇总
        samples-20261206.csv      # 每秒一行（跨天自动换文件，同一目录）
        checkpoint.json           # 累计电量断点（每 10 s 原子写，重启续计）
        checkpoint.json.lock      # 单实例锁（PID）
        events.jsonl              # 开始/中断/标记/结束 时间线

Why directories: an A/B comparison is just two directories, archiving is one `zip`, and a
crashed run leaves everything in place for the next process to resume.
"""

from __future__ import annotations

import json
import os
import pathlib
import secrets
import time
from dataclasses import asdict, dataclass, field
from typing import Any

META_NAME = "meta.json"
CHECKPOINT_NAME = "checkpoint.json"
EVENTS_NAME = "events.jsonl"
JOURNAL_PREFIX = "samples"


@dataclass
class SessionMeta:
    run_id: str
    name: str = ""
    started_at: float = field(default_factory=time.time)
    ended_at: float | None = None
    end_reason: str = ""
    device: str = ""
    firmware: str = ""
    calibration: dict[str, Any] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    totals: dict[str, Any] = field(default_factory=dict)
    resumed_at: list[float] = field(default_factory=list)
    notes: list[dict[str, Any]] = field(default_factory=list)

    @property
    def running(self) -> bool:
        return self.ended_at is None

    @property
    def duration_s(self) -> float:
        return (self.ended_at or time.time()) - self.started_at

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SessionMeta":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in payload.items() if k in known})


class SessionStore:
    """Creates, loads and lists session directories."""

    def __init__(self, root: str | pathlib.Path = "out/sessions") -> None:
        self.root = pathlib.Path(root)

    # ------------------------------------------------------------- creation
    def new_run_id(self) -> str:
        return time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)

    def create(self, name: str = "", meta: SessionMeta | None = None) -> SessionMeta:
        run_id = meta.run_id if meta else self.new_run_id()
        session = meta or SessionMeta(run_id=run_id, name=name or run_id)
        (self.root / run_id).mkdir(parents=True, exist_ok=True)
        self.save(session)
        return session

    def dir_for(self, run_id: str) -> pathlib.Path:
        return self.root / run_id

    def checkpoint_for(self, run_id: str) -> pathlib.Path:
        return self.dir_for(run_id) / CHECKPOINT_NAME

    def journal_dir_for(self, run_id: str) -> pathlib.Path:
        return self.dir_for(run_id)

    # ---------------------------------------------------------------- persist
    def save(self, meta: SessionMeta) -> None:
        directory = self.dir_for(meta.run_id)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / META_NAME
        tmp = path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(meta.to_dict(), fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    def load(self, run_id: str) -> SessionMeta | None:
        path = self.dir_for(run_id) / META_NAME
        if not path.exists():
            return None
        try:
            return SessionMeta.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, TypeError):
            return None

    def latest(self) -> SessionMeta | None:
        runs = self.list()
        return runs[0] if runs else None

    def list(self) -> list[SessionMeta]:
        if not self.root.exists():
            return []
        runs = []
        for child in self.root.iterdir():
            if not child.is_dir():
                continue
            meta = self.load(child.name)
            if meta is not None:
                runs.append(meta)
        # newest first; the run_id is the tie-breaker for two runs started in the same second
        runs.sort(key=lambda m: (m.started_at, m.run_id), reverse=True)
        return runs

    # ---------------------------------------------------------------- events
    def log_event(self, run_id: str, kind: str, **fields: Any) -> None:
        directory = self.dir_for(run_id)
        directory.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"t": time.time(), "kind": kind, **fields}, ensure_ascii=False)
        with (directory / EVENTS_NAME).open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
