"""控制命令引擎：把 start / stop / rename / export / status 做成可测试的纯逻辑。

为什么单独一层
--------------
Web UI、CLI ``ctl`` 子命令和自动化脚本需要同一套控制语义。如果各自实现，
错误码、返回结构和边界条件很快会漂移；而把 HTTP / argparse / 渲染留在
presentation 层，这里只做「命令 → 调 monitor / 数据集运算 → 结构化结果」，
就能用假 monitor 覆盖全部分支，不需要真机，也不会把 USB 异常漏到接口外面。

设计约定
--------
* 执行器只认结构化鸭子类型（``snapshot()`` / ``start()`` / ``stop()`` /
  ``begin_run()`` + ``run`` / ``store``），真实实现是
  :class:`src.interface.monitor.LongRunMonitor`。
* 所有可预期失败都变成 :class:`ControlError`，带稳定错误码；presentation 据此
  决定 HTTP 状态码或进程退出码，不允许底层异常裸奔。
* rename / export 的文件逻辑不属于控制面，委托给 ``dataset_ops``；该模块按契约
  延迟导入，缺失时给出明确错误而不是 ImportError。
"""

from __future__ import annotations

import importlib
import math
import pathlib
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "ALREADY_RUNNING",
    "BAD_REQUEST",
    "CommandResult",
    "ControlError",
    "ControlService",
    "ERROR_CODES",
    "EXPORT_FAILED",
    "NOT_FOUND",
    "NOT_RUNNING",
    "UNKNOWN_ACTION",
]

# 稳定错误码：presentation 层只依赖这些字符串，不要随手改字面量。
ALREADY_RUNNING = "already_running"
NOT_RUNNING = "not_running"
UNKNOWN_ACTION = "unknown_action"
BAD_REQUEST = "bad_request"
NOT_FOUND = "not_found"
EXPORT_FAILED = "export_failed"

ERROR_CODES = frozenset({
    ALREADY_RUNNING,
    NOT_RUNNING,
    UNKNOWN_ACTION,
    BAD_REQUEST,
    NOT_FOUND,
    EXPORT_FAILED,
})


class ControlError(Exception):
    """控制命令失败：``code`` 供上层映射，``message`` 面向用户。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        """与 :meth:`CommandResult.to_dict` 对称的失败结构，便于直接回 JSON。"""
        return {"ok": False, "code": self.code, "message": self.message}


@dataclass(frozen=True)
class CommandResult:
    """一条控制命令的执行结果；``to_dict()`` 可直接 json.dumps。"""

    ok: bool
    action: str
    data: dict[str, Any] = field(default_factory=dict)
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "data": dict(self.data),
            "message": self.message,
        }


def _as_float(value: Any, default: float = 0.0) -> float:
    """快照字段可能缺失、为 None 或非数值；统一成有限 float，保证 JSON 可序列化。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


class ControlService:
    """控制命令执行器：一个 monitor 协议对象 + 五个动作 + 一个分发入口。"""

    #: dispatch 支持的动作名（小写）
    ACTIONS = ("status", "start", "stop", "rename", "export")

    def __init__(self, monitor: Any) -> None:
        if monitor is None:
            raise ValueError("monitor 不能为 None")
        self._monitor = monitor

    # ------------------------------------------------------------- 公共命令
    def status(self) -> CommandResult:
        """返回固定的状态字段集合；缺字段补默认值，数值保证可 JSON 序列化。"""
        snap = self._snapshot()
        data: dict[str, Any] = {
            "connected": bool(snap.get("connected", False)),
            "session_running": bool(snap.get("session_running", False)),
            "run_id": str(snap.get("run_id") or ""),
            "run_name": str(snap.get("run_name") or ""),
            "energy_wh": _as_float(snap.get("energy_wh")),
            "energy_mwh": _as_float(snap.get("energy_mwh")),
            "elapsed_s": _as_float(snap.get("elapsed_s")),
            "average_power_w": _as_float(snap.get("average_power_w")),
            "v_last": _as_float(snap.get("v_last")),
            "i_last": _as_float(snap.get("i_last")),
            "p_last": _as_float(snap.get("p_last")),
            "sample_rate_hz": _as_float(snap.get("sample_rate_hz")),
            "gaps": _as_int(snap.get("gaps")),
            "journal_rows": _as_int(snap.get("journal_rows")),
            "run_dir": str(snap.get("run_dir") or ""),
        }
        if data["session_running"]:
            state = "采集中"
        elif data["connected"]:
            state = "已连接"
        else:
            state = "未连接"
        message = f"{state}" + (f"，当前会话 {data['run_id']}" if data["run_id"] else "")
        return CommandResult(True, "status", data, message)

    def start(self, name: str = "") -> CommandResult:
        """开始一次新测量。

        已有未结束的 run 时拒绝（``already_running``），避免悄悄覆盖用户正在看的
        数据；只有 run 已结束（例如 stop 之后）才允许再开。
        """
        if not isinstance(name, str):
            raise ControlError(BAD_REQUEST, "name 必须是字符串")
        clean_name = name.strip()
        snap = self._snapshot()

        run_id, current_name, is_open = self._run_state(snap)
        if is_open:
            label = current_name or "未命名"
            raise ControlError(
                ALREADY_RUNNING,
                f"已在采集：{run_id}（{label}），请先停止当前测量",
            )

        try:
            # 进程没起来时先起；已经由宿主启动的 monitor 不重复 start()。
            running = bool(snap.get("session_running")) or bool(
                getattr(self._monitor, "running", False)
            )
        except Exception as exc:  # noqa: BLE001 - 统一转 ControlError
            raise ControlError(BAD_REQUEST, f"读取 monitor 运行状态失败：{exc}") from exc

        try:
            if not running:
                self._monitor.start()
            run = self._ensure_open_run()
        except ControlError:
            raise
        except Exception as exc:  # noqa: BLE001 - 协议层任何异常都不许裸奔
            raise ControlError(BAD_REQUEST, f"启动测量失败：{exc}") from exc

        try:
            new_run_id = str(getattr(run, "run_id", "") or "")
            run_name = str(getattr(run, "name", "") or "")
        except Exception as exc:  # noqa: BLE001
            raise ControlError(BAD_REQUEST, f"读取新会话信息失败：{exc}") from exc

        if not new_run_id:
            # 极简 monitor 可能只把 run_id 放进 snapshot。
            after = self._snapshot()
            new_run_id = str(after.get("run_id") or "")
            run_name = run_name or str(after.get("run_name") or "")
        if not new_run_id:
            raise ControlError(BAD_REQUEST, "monitor 未返回新的 run_id")

        if clean_name:
            run_name = self._apply_name(run, clean_name)

        return CommandResult(
            True,
            "start",
            {"run_id": new_run_id, "name": run_name},
            f"已开始测量：{new_run_id}（{run_name}）",
        )

    def stop(self) -> CommandResult:
        """结束当前测量；没有进行中的 run 时返回 ``not_running``。"""
        snap = self._snapshot()
        run_id, _run_name, is_open = self._run_state(snap)
        if not is_open:
            raise ControlError(NOT_RUNNING, "当前没有进行中的测量")

        run = self._run_object()
        try:
            self._monitor.stop()
        except Exception as exc:  # noqa: BLE001
            raise ControlError(BAD_REQUEST, f"停止测量失败：{exc}") from exc

        try:
            after = self._snapshot()
        except ControlError:
            # stop 已经成功；状态读取失败不应该把「已停止」误报成失败。
            after = snap

        duration_s = self._duration_s(run, after)
        energy_mwh = _as_float(after.get("energy_mwh"), _as_float(snap.get("energy_mwh")))
        return CommandResult(
            True,
            "stop",
            {
                "run_id": run_id,
                "duration_s": duration_s,
                "energy_mwh": energy_mwh,
            },
            f"已停止测量：{run_id}，时长 {duration_s:.1f}s，累计 {energy_mwh:.3f} mWh",
        )

    def rename(self, run_id: str, new_name: str) -> CommandResult:
        """改会话显示名（run_id 不变）。文件写入交给 ``dataset_ops``。"""
        clean_id = self._clean_run_id(run_id)
        if not isinstance(new_name, str):
            raise ControlError(BAD_REQUEST, "new_name 必须是字符串")
        clean_name = new_name.strip()
        if not clean_name:
            raise ControlError(BAD_REQUEST, "new_name 不能为空")

        session_dir = self._session_dir()
        ops = self._dataset_ops()
        try:
            meta = ops.rename_session(session_dir, clean_id, clean_name)
        except (FileNotFoundError, ValueError) as exc:
            # dataset_ops 用 ValueError 表示「会话不存在 / meta.json 不可解析」
            raise ControlError(NOT_FOUND, f"找不到会话：{clean_id}（{exc}）") from exc
        except Exception as exc:  # noqa: BLE001
            raise ControlError(BAD_REQUEST, f"重命名失败：{exc}") from exc

        applied = str(getattr(meta, "name", "") or clean_name)
        return CommandResult(
            True,
            "rename",
            {"run_id": clean_id, "name": applied, "session_dir": str(session_dir)},
            f"已重命名：{clean_id} → {applied}",
        )

    def export(self, run_id: str, out_dir: str | pathlib.Path | None = None) -> CommandResult:
        """导出会话报告包（zip）。文件写入交给 ``dataset_ops``。"""
        clean_id = self._clean_run_id(run_id)
        if out_dir is not None and not isinstance(out_dir, (str, pathlib.Path)):
            raise ControlError(BAD_REQUEST, "out_dir 必须是路径字符串或 None")
        if isinstance(out_dir, str) and not out_dir.strip():
            out_dir = None  # 空串等于没指定，避免落到当前目录

        session_dir = self._session_dir()
        ops = self._dataset_ops()
        try:
            target = ops.export_session(session_dir, clean_id, out_dir=out_dir)
        except (FileNotFoundError, ValueError) as exc:
            # dataset_ops 对「会话不存在 / 缺少 samples CSV」都抛 ValueError：
            # 这是数据不存在，不是导出过程失败，应报 not_found。
            raise ControlError(NOT_FOUND, f"找不到可导出的会话：{clean_id}（{exc}）") from exc
        except Exception as exc:  # noqa: BLE001
            raise ControlError(EXPORT_FAILED, f"导出失败：{exc}") from exc

        if target is None:
            raise ControlError(EXPORT_FAILED, f"导出未生成文件：{clean_id}")

        target_text = str(target)
        out_text = str(out_dir) if out_dir is not None else ""
        return CommandResult(
            True,
            "export",
            {"run_id": clean_id, "path": target_text, "out_dir": out_text},
            f"已导出：{clean_id} → {target_text}",
        )

    def dispatch(self, action: str, payload: dict[str, Any] | None = None) -> CommandResult:
        """按名字分发命令；HTTP/CLI 只需要把请求转成 ``(action, payload)``。"""
        try:
            return self._dispatch(action, payload)
        except ControlError:
            raise
        except Exception as exc:  # noqa: BLE001 - 分发层兜底，仍不裸奔
            raise ControlError(BAD_REQUEST, f"命令执行失败：{exc}") from exc

    # ------------------------------------------------------------- 内部实现
    def _dispatch(self, action: str, payload: dict[str, Any] | None) -> CommandResult:
        if not isinstance(action, str) or not action.strip():
            raise ControlError(UNKNOWN_ACTION, f"未知控制命令：{action!r}")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise ControlError(BAD_REQUEST, "payload 必须是 JSON 对象（dict）")

        key = action.strip().lower()
        if key == "status":
            return self.status()
        if key == "start":
            value = payload.get("name", "")
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise ControlError(BAD_REQUEST, "name 必须是字符串")
            return self.start(value)
        if key == "stop":
            return self.stop()
        if key == "rename":
            run_id = payload.get("run_id", "")
            # 兼容 HTTP 层只传 "name" 的写法；标准字段仍是 new_name。
            new_name = payload.get("new_name", payload.get("name", ""))
            if not isinstance(run_id, str):
                raise ControlError(BAD_REQUEST, "run_id 必须是字符串")
            if not isinstance(new_name, str):
                raise ControlError(BAD_REQUEST, "new_name 必须是字符串")
            return self.rename(run_id, new_name)
        if key == "export":
            run_id = payload.get("run_id", "")
            if not isinstance(run_id, str):
                raise ControlError(BAD_REQUEST, "run_id 必须是字符串")
            out_dir = payload.get("out_dir")
            if out_dir is not None and not isinstance(out_dir, (str, pathlib.Path)):
                raise ControlError(BAD_REQUEST, "out_dir 必须是路径字符串或 None")
            return self.export(run_id, out_dir)
        raise ControlError(UNKNOWN_ACTION, f"未知控制命令：{action}")

    def _snapshot(self) -> dict[str, Any]:
        """读一次 monitor 快照；异常统一转成 ControlError。"""
        try:
            snap = self._monitor.snapshot()
        except Exception as exc:  # noqa: BLE001
            raise ControlError(BAD_REQUEST, f"读取 monitor 状态失败：{exc}") from exc
        if not isinstance(snap, dict):
            raise ControlError(BAD_REQUEST, "monitor.snapshot() 返回的不是字典")
        return snap

    def _run_object(self) -> Any:
        try:
            return getattr(self._monitor, "run", None)
        except Exception as exc:  # noqa: BLE001
            raise ControlError(BAD_REQUEST, f"读取 monitor.run 失败：{exc}") from exc

    def _run_state(self, snap: dict[str, Any] | None = None) -> tuple[str, str, bool]:
        """返回 ``(run_id, name, 是否有未结束的 run)``。

        以 ``monitor.run`` 的 ``ended_at`` 为准（真实实现是 SessionMeta）；
        没有 run 属性时才退回 snapshot 的 ``run_id`` / ``run_end_reason``。
        """
        run = self._run_object()
        if run is not None:
            try:
                run_id = str(getattr(run, "run_id", "") or "")
                name = str(getattr(run, "name", "") or "")
                ended_at = getattr(run, "ended_at", None)
            except Exception as exc:  # noqa: BLE001
                raise ControlError(BAD_REQUEST, f"读取测量会话信息失败：{exc}") from exc
            return run_id, name, bool(run_id) and ended_at is None

        if snap is None:
            snap = self._snapshot()
        run_id = str(snap.get("run_id") or "")
        name = str(snap.get("run_name") or "")
        ended = bool(snap.get("run_end_reason"))
        return run_id, name, bool(run_id) and not ended

    def _ensure_open_run(self) -> Any:
        """拿到当前未结束的 run；没有就让 monitor 新建一个。"""
        run = self._run_object()
        if run is not None:
            try:
                if str(getattr(run, "run_id", "") or "") and getattr(run, "ended_at", None) is None:
                    return run
            except Exception as exc:  # noqa: BLE001
                raise ControlError(BAD_REQUEST, f"读取测量会话信息失败：{exc}") from exc
        try:
            run = self._monitor.begin_run()
            if run is None:
                run = self._run_object()
        except Exception as exc:  # noqa: BLE001
            raise ControlError(BAD_REQUEST, f"创建测量会话失败：{exc}") from exc
        if run is None:
            raise ControlError(BAD_REQUEST, "monitor 未返回新的测量会话")
        return run

    @staticmethod
    def _apply_name(run: Any, name: str) -> str:
        """尽量把 ``name`` 写到新 run 上；只读实现则保留其真实名称。"""
        try:
            run.name = name
            applied = getattr(run, "name", name)
            return str(applied or name)
        except Exception:  # noqa: BLE001 - 命名失败不推翻已开始的测量
            try:
                return str(getattr(run, "name", "") or "")
            except Exception:  # noqa: BLE001
                return ""

    @staticmethod
    def _duration_s(run: Any, snap: dict[str, Any]) -> float:
        if run is not None:
            try:
                value = float(getattr(run, "duration_s"))
            except Exception:  # noqa: BLE001 - 简单 run 对象可能没有 duration_s
                value = None
            if value is not None and math.isfinite(value):
                return max(0.0, value)
        return max(0.0, _as_float(snap.get("elapsed_s")))

    @staticmethod
    def _clean_run_id(run_id: str) -> str:
        if not isinstance(run_id, str):
            raise ControlError(BAD_REQUEST, "run_id 必须是字符串")
        clean = run_id.strip()
        if not clean:
            raise ControlError(BAD_REQUEST, "run_id 不能为空")
        if "/" in clean or "\\" in clean or clean in (".", ".."):
            raise ControlError(BAD_REQUEST, f"非法 run_id：{clean!r}")
        return clean

    def _session_dir(self) -> pathlib.Path:
        """会话根目录：优先 ``snapshot()['run_dir']`` 的父目录，其次 store.root。"""
        snap = self._snapshot()
        raw = str(snap.get("run_dir") or "").strip()
        if raw:
            path = pathlib.Path(raw)
            parent = path.parent
            if parent != path and str(parent) not in ("", "."):
                return parent

        try:
            store = getattr(self._monitor, "store", None)
            root = getattr(store, "root", None) if store is not None else None
        except Exception as exc:  # noqa: BLE001
            raise ControlError(BAD_REQUEST, f"读取 monitor.store 失败：{exc}") from exc
        if root:
            return pathlib.Path(root)
        return pathlib.Path("out") / "sessions"

    @staticmethod
    def _dataset_ops() -> Any:
        """延迟导入数据集运算模块，避免控制层在 dataset_ops 未就绪时整体不可用。"""
        module_name = f"{__package__}.dataset_ops" if __package__ else "src.interface.dataset_ops"
        try:
            return importlib.import_module(module_name)
        except ImportError as exc:
            raise ControlError(
                BAD_REQUEST,
                "数据集运算模块 dataset_ops 不可用（rename / export 依赖它）",
            ) from exc