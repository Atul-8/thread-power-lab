"""Dataset operations on one session: rename it, export a shareable bundle, annotate it.

Why this module exists
----------------------
A session directory already holds everything a measurement produced, but the raw layout is
not what a *person* wants: the name shown in the UI lives in ``meta.json``, the analysis
lives in several formats (report.md / analysis text / per-minute CSV), and "what was being
tested" is knowledge that only arrives after the run.  These are dataset chores, not
measurement logic, so they belong in the interface layer: presentation stays free of file
formats, and core stays free of presentation concerns.

Invariants this module keeps
----------------------------
* **The run_id and the directory name never change.**  ``checkpoint.json``,
  ``checkpoint.json.lock``, ``events.jsonl`` and any external reference are keyed by the
  run_id; renaming the directory would orphan them, so only ``meta.json["name"]`` moves.
* **meta.json is replaced atomically** (temp file + ``os.replace``): a crash mid-write can
  never leave a half-written meta that ``SessionStore.load`` would silently drop.
* **Unknown meta.json keys survive.**  We mutate the raw JSON document instead of
  round-tripping through ``SessionMeta``, so fields added by a newer app version are not
  lost just because this version's dataclass does not know them.
* **Samples CSVs are read-only here.**  The merged, multi-day view comes from
  ``history.merged_samples``; this module never rewrites a samples file.
* **The export is a plain zip** (stdlib ``zipfile`` + ``ZIP_DEFLATED``): no external tool,
  one file to hand over, listable by anything.
"""

from __future__ import annotations

import json
import os
import pathlib
import tempfile
import time
import zipfile
from typing import Any

from ..core.report import Report, build_report, render_markdown, write_per_minute_csv
from ..core.sessions import SessionMeta, SessionStore
from .analyze import SessionAnalysis, analyze_session, render_analysis_text
from .history import merged_samples

#: 名字的最大字符数（中文按 1 个字符算）；超出部分直接截断
MAX_NAME_CHARS = 64

#: 导出包的 5 个条目，顺序即 zip 内的写入顺序（UI 预览与导出共用这一份清单）
EXPORT_ENTRIES: tuple[str, ...] = (
    "meta.json",
    "samples.csv",
    "report.md",
    "analysis.md",
    "per-minute.csv",
)

#: 默认导出目录：``<session_dir>/../exports/``
EXPORTS_DIRNAME = "exports"


# ---------------------------------------------------------------- helpers
def _store(session_dir: str | pathlib.Path) -> SessionStore:
    return SessionStore(session_dir)


def _meta_path(store: SessionStore, run_id: str) -> pathlib.Path:
    return store.dir_for(run_id) / "meta.json"


def _read_raw(store: SessionStore, run_id: str) -> dict[str, Any]:
    """读取 meta.json 的原始 JSON 文档；会话不存在或内容不可解析都按「找不到会话」处理。"""
    path = _meta_path(store, run_id)
    if not path.exists():
        raise ValueError(f"找不到会话 {run_id}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"找不到会话 {run_id}（meta.json 无法解析：{exc}）") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"找不到会话 {run_id}（meta.json 结构异常）")
    payload.setdefault("run_id", run_id)
    return payload


def _atomic_write_json(path: pathlib.Path, payload: dict[str, Any]) -> None:
    """临时文件 + fsync + os.replace：磁盘上的 meta.json 永远是「旧的」或「新的」。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _default_out_dir(store: SessionStore) -> pathlib.Path:
    return store.root.parent / EXPORTS_DIRNAME


def _per_minute_bytes(report: Report) -> bytes:
    """per-minute CSV 的字节；复用 core 的写出函数，保证与 make_report 的格式一致。

    写进临时目录再读回，是为了不把文件留在 exports/ 或会话目录里；目录随即删除。
    """
    with tempfile.TemporaryDirectory(prefix="lot-power-export-") as tmp:
        path = write_per_minute_csv(report, pathlib.Path(tmp) / "per-minute.csv")
        return path.read_bytes()


def _build_entries(store: SessionStore, run_id: str) -> dict[str, bytes]:
    """把导出包的全部条目在内存里准备好（键与 ``EXPORT_ENTRIES`` 一致）。

    导出与预览共用这一个函数，所以 ``export_summary`` 报的字节数就是最终 zip 的字节数。
    """
    raw = _read_raw(store, run_id)                      # 不存在 -> ValueError
    merged = merged_samples(store.root, run_id)
    if merged is None:
        raise ValueError(
            f"会话 {run_id} 缺少 samples CSV（samples-YYYYMMDD.csv），无法导出")

    name = str(raw.get("name") or run_id)
    analysis: SessionAnalysis | None = analyze_session(store.root, run_id)
    # 分析能跑通就复用它已经建好的 Report，避免同一份 CSV 解析两遍
    report: Report = analysis.report if analysis is not None else build_report(merged)

    if analysis is not None:
        analysis_text = render_analysis_text(analysis)
    else:
        # 有 CSV 但行不可用（例如只有表头）时仍然给一份说明，保证 5 个条目齐全
        analysis_text = f"# 分析报告 · {name}（{run_id}）\n\n数据不足，无法生成分析。\n"

    return {
        "meta.json": _meta_path(store, run_id).read_bytes(),
        "samples.csv": merged.read_bytes(),             # 只读，不改动原文件
        "report.md": render_markdown(
            report, title=f"功耗测量报告 · {name}（{run_id}）").encode("utf-8"),
        "analysis.md": analysis_text.encode("utf-8"),
        "per-minute.csv": _per_minute_bytes(report),
    }


# ---------------------------------------------------------------- operations
def rename_session(session_dir: str | pathlib.Path, run_id: str, new_name: str) -> SessionMeta:
    """给会话起一个人能看懂的名字。

    只改 ``meta.json`` 的 ``name``；``run_id``、目录名、samples/checkpoint/events 均不动
    （否则 checkpoint 与 lock 会失去归属）。首尾空白会被去掉，超过
    ``MAX_NAME_CHARS``（64）的部分截断——返回值里就是最终落盘的名字。
    """
    store = _store(session_dir)
    raw = _read_raw(store, run_id)
    clean = (new_name or "").strip()
    if not clean:
        raise ValueError("名字不能为空")
    final_name = clean[:MAX_NAME_CHARS]
    raw["name"] = final_name
    _atomic_write_json(_meta_path(store, run_id), raw)
    return SessionMeta.from_dict(raw)


def export_session(session_dir: str | pathlib.Path, run_id: str,
                   out_dir: str | pathlib.Path | None = None) -> pathlib.Path:
    """导出一个 ``<run_id>.zip`` 分析包，返回最终 zip 路径。

    包内固定 5 个条目：``meta.json``、``samples.csv``（跨天已合并）、``report.md``、
    ``analysis.md``、``per-minute.csv``。默认写到 ``<session_dir>/../exports/``。

    覆盖策略：**同名 zip 已存在则直接覆盖**——写入先在 ``.zip.tmp`` 上完成、再
    ``os.replace`` 换名，所以覆盖过程中断时旧 zip 仍完整可用，不会留下半截包。

    缺失前置数据时不生成空包，直接抛 ``ValueError`` 说明缺了什么。
    """
    store = _store(session_dir)
    entries = _build_entries(store, run_id)             # 校验先做，避免留半成品
    dest = pathlib.Path(out_dir) if out_dir is not None else _default_out_dir(store)
    dest.mkdir(parents=True, exist_ok=True)
    zip_path = dest / f"{run_id}.zip"

    tmp = zip_path.with_name(zip_path.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as bundle:
            for entry in EXPORT_ENTRIES:
                bundle.writestr(entry, entries[entry])
        os.replace(tmp, zip_path)                       # 覆盖同名旧包
    finally:
        tmp.unlink(missing_ok=True)                     # 成功时已是空操作，失败时清理
    return zip_path


def export_summary(session_dir: str | pathlib.Path, run_id: str) -> dict[str, Any]:
    """预览一次导出：返回条目清单与各自字节数，供 UI 在落盘前展示。

    不生成 zip，也不在 exports/ 或会话目录留下任何文件；per-minute CSV 仅在临时目录里
    算出行数/字节数后立即删除。报错条件与 :func:`export_session` 完全一致。
    """
    store = _store(session_dir)
    entries = _build_entries(store, run_id)
    raw = _read_raw(store, run_id)
    return {
        "run_id": run_id,
        "name": str(raw.get("name") or ""),
        "zip_name": f"{run_id}.zip",
        "entries": [{"name": entry, "bytes": len(entries[entry])}
                    for entry in EXPORT_ENTRIES],
        "total_bytes": sum(len(entries[entry]) for entry in EXPORT_ENTRIES),
    }


def add_note(session_dir: str | pathlib.Path, run_id: str, text: str) -> SessionMeta:
    """往 ``meta.notes`` 追加一条 ``{"t": 时间戳, "text": 文本}``。

    文本原样保存（是否裁剪由调用方决定）。时间戳保证严格递增：同一毫秒内连记两条时，
    后一条至少比前一条大 1 微秒，否则 UI 按 t 排序会出现两条备注来回跳。
    """
    store = _store(session_dir)
    raw = _read_raw(store, run_id)
    notes = raw.get("notes")
    if not isinstance(notes, list):
        notes = []
    previous = 0.0
    if notes and isinstance(notes[-1], dict):
        try:
            previous = float(notes[-1].get("t", 0.0))
        except (TypeError, ValueError):
            previous = 0.0
    now = time.time()
    stamp = now if now > previous else previous + 1e-6
    notes.append({"t": stamp, "text": text})
    raw["notes"] = notes
    _atomic_write_json(_meta_path(store, run_id), raw)
    return SessionMeta.from_dict(raw)