"""Long-run measurement GUI (Tkinter): accumulated energy is the primary readout.

Built for measurements that last hours to days:

* hero number = 累计电量 (Wh) with mWh below, plus 运行时长 / 平均功率 / 中断次数
* live V, I, P and peak values
* 10 s waveform, min/max envelope (short current spikes stay visible)
* journal path + row count, checkpoint saved every 10 s by the monitor itself

Run:  python -m src.presentation.gui.monitor_app      (run.bat launches this)
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import messagebox, ttk

import numpy as np

from ...interface.monitor import LongRunMonitor, MonitorConfig, producer_pid
from ...interface.stream_server import DEFAULT_PORT, StreamClient, stream_available
from ...shared import constants as C
from .app import WaveCanvas, decimate, eng  # shared rendering helpers

BG = "#0d1117"
PANEL = "#161b22"
LINE = "#21262d"
FG = "#e6edf3"
DIM = "#8b949e"
ACCENT = "#2f81f7"
VOLT = "#ffd166"
CURR = "#4cc9f0"
ENERGY = "#7ee787"
OK = "#3fb950"
BAD = "#f85149"

UI_INTERVAL_MS = 250
WINDOW_S = 10.0


def human_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86_400)
    hours, rem = divmod(rem, 3_600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days} 天 {hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class RemoteSource:
    """Viewer mode: consume another process's stream (this process never opens the device)."""

    label = "观看模式"

    def __init__(self, port: int = DEFAULT_PORT) -> None:
        self._client = StreamClient(port=port)
        self._points: deque[np.ndarray] = deque(maxlen=20)  # ~20 x 1 s of decimated points
        self._status: dict = {}
        self._errors = 0
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="stream-viewer", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            for msg in self._client.messages():
                if self._stop:
                    break
                kind = msg.get("type")
                if kind == "wave" and msg.get("v"):
                    self._points.append(np.asarray(msg["v"], dtype=np.float32))
                    self._points[-1] = self._points[-1]
                    self._last_wave = msg
                elif kind == "status":
                    self._status = msg
        except Exception:  # noqa: BLE001 - the window keeps working, just stale
            self._errors += 1

    def snapshot(self) -> dict:
        monitor = dict(self._status.get("monitor") or {})
        monitor.setdefault("v_last", 0.0)
        monitor.setdefault("i_last", 0.0)
        monitor.setdefault("p_last", 0.0)
        monitor["connected"] = True
        monitor["session_running"] = True
        monitor["remote"] = True
        monitor["viewers"] = self._status.get("clients", 0)
        monitor.setdefault("journal_rows", 0)
        monitor.setdefault("journal_path", "")
        monitor.setdefault("checkpoint", "")
        monitor.setdefault("gaps", 0)
        monitor.setdefault("sample_rate_hz", 10_000)
        monitor.setdefault("dropped_packets", 0)
        monitor.setdefault("frames", 0)
        monitor["remote_errors"] = self._errors
        return monitor

    def window(self, seconds: float) -> tuple[np.ndarray, np.ndarray]:
        last = getattr(self, "_last_wave", None)
        if not last:
            return np.empty(0, dtype=np.float32), np.empty(0, dtype=np.float32)
        # the producer sends a min/max envelope; show the band centre as the line
        v = np.asarray(last["v"], dtype=np.float32)
        i = np.asarray(last["i"], dtype=np.float32)
        return v, i

    def window_envelope(self):
        last = getattr(self, "_last_wave", None)
        if not last:
            return None
        return (
            np.asarray(last["v"], dtype=np.float32), np.asarray(last["i"], dtype=np.float32),
            np.asarray(last["v_lo"], dtype=np.float32), np.asarray(last["v_hi"], dtype=np.float32),
            np.asarray(last["i_lo"], dtype=np.float32), np.asarray(last["i_hi"], dtype=np.float32),
        )

    def stop(self) -> None:
        self._stop = True
        self._client.close()


class MonitorWindow(tk.Tk):
    def __init__(self, source, config_obj: MonitorConfig | None = None,
                 alert_rules: list | None = None) -> None:
        super().__init__()
        self.local = isinstance(source, LongRunMonitor)
        suffix = "" if self.local else "  ·  观看模式"
        self.title("IoT Power CC · 累计功耗监测" + suffix)
        self.geometry("1180x820")
        self.minsize(880, 620)
        self.configure(bg=BG)

        # ttk 的 vista/xpnative 主题会忽略 background 设置（表格变成白底），
        # 这里统一用 clam，保证历史表格是深色。
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        self.config_obj = config_obj
        self.monitor = source
        # 告警引擎：规则来自 CLI 参数，缺省用通用阈值
        from ...interface.alerting import AlertEngine, default_rules

        self.alert_engine = AlertEngine(alert_rules if alert_rules is not None else default_rules())
        self._alert_panel: tk.Frame | None = None
        self._alert_label: tk.Label | None = None
        self._last_alert_count = 0
        self._build_ui()
        if self.local:
            self.monitor.start()
        self.after(UI_INTERVAL_MS, self._tick)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        top = tk.Frame(self, bg=PANEL)
        top.pack(fill="x")
        self.lbl_state = tk.Label(top, text="启动中…", bg=PANEL, fg=DIM,
                                  font=("Microsoft YaHei UI", 11, "bold"))
        self.lbl_state.pack(side="left", padx=14, pady=10)

        buttons = [("打开日志目录", self.open_journal_dir), ("历史记录", self.show_history)]
        if self.local:
            buttons += [("保存断点", self.save_checkpoint), ("清零重新累计", self.reset_totals)]
        for text, cmd in buttons:
            tk.Button(top, text=text, command=cmd, relief="flat", bg=PANEL, fg=FG,
                      activebackground=LINE, padx=12, pady=3,
                      font=("Microsoft YaHei UI", 9)).pack(side="right", padx=6, pady=8)

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=10)

        # ---- 告警条（有活动告警时才显示）
        self._alert_panel = tk.Frame(body, bg="#3d1d1d", highlightbackground=BAD,
                                     highlightthickness=1)
        alert_head = tk.Frame(self._alert_panel, bg="#3d1d1d")
        alert_head.pack(fill="x", padx=10, pady=(6, 0))
        tk.Label(alert_head, text="⚠ 告警", bg="#3d1d1d", fg=BAD,
                 font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
        tk.Button(alert_head, text="全部清除", command=self.clear_alerts, relief="flat",
                  bg="#3d1d1d", fg=DIM, padx=8, pady=1,
                  font=("Microsoft YaHei UI", 9)).pack(side="right")
        self._alert_label = tk.Label(self._alert_panel, text="", bg="#3d1d1d", fg="#ffb3ae",
                                     anchor="w", justify="left",
                                     font=("Consolas", 10))
        self._alert_label.pack(fill="x", padx=12, pady=(0, 8))
        # 初始隐藏，首次触发时 pack

        # ---- hero: accumulated energy
        self._hero = tk.Frame(body, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        self._hero.pack(fill="x")
        hero = self._hero
        left = tk.Frame(hero, bg=PANEL)
        left.pack(side="left", fill="both", expand=True, padx=18, pady=12)
        tk.Label(left, text="累计电量", bg=PANEL, fg=DIM,
                 font=("Microsoft YaHei UI", 10)).pack(anchor="w")
        self.lbl_energy = tk.Label(left, text="0.0000 Wh", bg=PANEL, fg=ENERGY,
                                   font=("Consolas", 40, "bold"))
        self.lbl_energy.pack(anchor="w")
        self.lbl_energy_sub = tk.Label(left, text="0.00 mWh · 0 J", bg=PANEL, fg=DIM,
                                       font=("Consolas", 11))
        self.lbl_energy_sub.pack(anchor="w")

        right = tk.Frame(hero, bg=PANEL)
        right.pack(side="right", fill="y", padx=18, pady=12)
        self.lbl_elapsed = self._stat(right, "运行时长", "00:00:00")
        self.lbl_avg_power = self._stat(right, "平均功率", "—")
        self.lbl_gaps = self._stat(right, "中断次数", "0")

        # ---- live values
        cards = tk.Frame(body, bg=BG)
        cards.pack(fill="x", pady=(10, 0))
        self.lbl_v = self._card(cards, "电压", VOLT)
        self.lbl_i = self._card(cards, "电流", CURR)
        self.lbl_p = self._card(cards, "功率", FG)
        self.lbl_peak = self._card(cards, "峰值电流", FG)
        self.lbl_range = self._card(cards, "电压范围", FG)

        # ---- waveform (voltage, current)
        self.canvas_v = WaveCanvas(body, VOLT, "电压 V（最近 10 s）", "V")
        self.canvas_v.pack(fill="both", expand=True, pady=(10, 6))
        self.canvas_i = WaveCanvas(body, CURR, "电流 I（最近 10 s）", "A")
        self.canvas_i.pack(fill="both", expand=True, pady=(0, 6))

        self.lbl_status = tk.Label(self, text="", bg=PANEL, fg=DIM, anchor="w",
                                   font=("Consolas", 9))
        self.lbl_status.pack(fill="x", side="bottom", ipady=4)

    def _stat(self, parent: tk.Misc, title: str, initial: str) -> tk.Label:
        row = tk.Frame(parent, bg=PANEL)
        row.pack(side="top", anchor="e", pady=2)
        tk.Label(row, text=title, bg=PANEL, fg=DIM, width=8, anchor="e",
                 font=("Microsoft YaHei UI", 9)).pack(side="left")
        value = tk.Label(row, text=initial, bg=PANEL, fg=FG, width=14, anchor="e",
                         font=("Consolas", 13))
        value.pack(side="left")
        return value

    def _card(self, parent: tk.Misc, title: str, color: str) -> tk.Label:
        cell = tk.Frame(parent, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        cell.pack(side="left", fill="both", expand=True, padx=3)
        tk.Label(cell, text=title, bg=PANEL, fg=DIM,
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10, pady=(7, 0))
        value = tk.Label(cell, text="—", bg=PANEL, fg=color, font=("Consolas", 17))
        value.pack(anchor="w", padx=10, pady=(0, 7))
        return value

    # -------------------------------------------------------------- actions
    def save_checkpoint(self) -> None:
        if self.config_obj is None:
            return
        self.monitor.checkpoint_now()
        run = getattr(self.monitor, "run", None)
        where = self.monitor.store.checkpoint_for(run.run_id) if run else self.config_obj.session_dir
        self.lbl_status.configure(text=f"断点已保存：{where}")

    def reset_totals(self) -> None:
        if self.config_obj is None:
            return
        if not messagebox.askyesno("清零重新累计",
                                   "会把累计电量归零（日志文件不会被删除，继续追加）。\n确认开始新的测量？"):
            return
        self.monitor.reset_totals()
        self.lbl_status.configure(text="已清零，新的累计从 0 开始")

    def open_journal_dir(self) -> None:
        base = None
        if self.config_obj is not None:
            base = self.config_obj.session_dir
        elif getattr(self, "_last_journal_path", ""):
            base = pathlib.Path(self._last_journal_path).parent
        path = (base or pathlib.Path("out/sessions")).resolve()
        path.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606 - user initiated
            else:
                subprocess.Popen(["xdg-open", str(path)])  # noqa: S603, S607
        except Exception as exc:  # noqa: BLE001
            messagebox.showinfo("日志目录", f"{path}\n\n打开失败：{exc}")

    # ---------------------------------------------------------------- history
    def show_history(self) -> None:
        if self.config_obj is not None:
            target = self.config_obj.session_dir
        elif getattr(self, "_last_journal_path", ""):
            target = pathlib.Path(self._last_journal_path).parent
        else:
            target = pathlib.Path("out/sessions")
        HistoryWindow(self, target)

    # ---------------------------------------------------------------- alerts
    def _feed_alerts(self, snapshot: dict) -> None:
        """Push one snapshot into the alert engine and refresh the banner."""
        try:
            self.alert_engine.feed(snapshot)
        except Exception:  # noqa: BLE001 - an alert bug must never stop acquisition
            pass
        active = self.alert_engine.active()
        if active:
            if self._alert_panel is not None and not self._alert_panel.winfo_ismapped():
                self._alert_panel.pack(fill="x", pady=(0, 10), before=self._hero)
            lines = []
            for alert in active[:4]:
                stamp = time.strftime("%H:%M:%S", time.localtime(alert.raised_at))
                lines.append(f"[{stamp}] {alert.message}")
            if len(active) > 4:
                lines.append(f"… 另有 {len(active) - 4} 条")
            if self._alert_label is not None:
                self._alert_label.configure(text="\n".join(lines))
        elif self._alert_panel is not None and self._alert_panel.winfo_ismapped():
            self._alert_panel.pack_forget()
        self._last_alert_count = len(active)

    def clear_alerts(self) -> None:
        self.alert_engine.clear()
        if self._alert_panel is not None and self._alert_panel.winfo_ismapped():
            self._alert_panel.pack_forget()

    # ----------------------------------------------------------------- loop
    def _tick(self) -> None:
        try:
            snap = self.monitor.snapshot()
            self._feed_alerts(snap)
            self._render(snap)
        except Exception as exc:  # noqa: BLE001 - a UI glitch must not stop the run
            self.lbl_status.configure(text=f"界面异常：{exc}")
        finally:
            self.after(UI_INTERVAL_MS, self._tick)

    def _render(self, s: dict) -> None:
        running = s.get("session_running")
        if s.get("remote"):
            self.lbl_state.configure(text=f"观看中 · 采集端看着 {s.get('viewers', '?')} 个消费者", fg=OK)
        elif running:
            self.lbl_state.configure(text="采集中", fg=OK)
        elif s.get("connected"):
            self.lbl_state.configure(text="重连中…", fg=BAD)
        else:
            self.lbl_state.configure(text=f"未连接 · {str(s.get('last_error', ''))[:48]}", fg=BAD)

        energy_wh = s.get("energy_wh", 0.0)
        self.lbl_energy.configure(text=f"{energy_wh:.4f} Wh")
        self.lbl_energy_sub.configure(
            text=f"{s.get('energy_mwh', 0.0):.3f} mWh · {s.get('energy_j', 0.0):.1f} J"
                 + ("  (含上次断点续计)" if s.get("resumed") else "")
        )
        self.lbl_elapsed.configure(text=human_duration(s.get("elapsed_s", 0)))
        self.lbl_avg_power.configure(text=eng(s.get("average_power_w"), "W"))
        self.lbl_gaps.configure(text=str(s.get("gaps", 0)))

        self.lbl_v.configure(text=eng(s.get("v_last"), "V"))
        self.lbl_i.configure(text=eng(s.get("i_last"), "A"))
        self.lbl_p.configure(text=eng(s.get("p_last"), "W"))
        self.lbl_peak.configure(text=eng(s.get("i_max"), "A"))
        self.lbl_range.configure(text=f"{s.get('v_min', 0):.2f}~{s.get('v_max', 0):.2f} V")

        envelope = getattr(self.monitor, "window_envelope", None)
        if callable(envelope) and envelope() is not None:
            v_mid, i_mid, v_lo, v_hi, i_lo, i_hi = envelope()
        else:
            voltage, current = self.monitor.window(WINDOW_S)
            v_mid, i_mid, v_lo, v_hi, i_lo, i_hi = decimate(voltage, current)
        span = f"{WINDOW_S:g} s"
        self.canvas_v.render(v_mid, v_lo, v_hi, span)
        self.canvas_i.render(i_mid, i_lo, i_hi, span)

        hub = s.get("hub") or {}
        hub_text = ""
        if hub:
            hub_text = f" · 总线 {hub.get('published', 0)} 条/丢弃 {hub.get('dropped', 0)}"
        if s.get("journal_path"):
            self._last_journal_path = s["journal_path"]
        run_text = f" · 会话 {s['run_id']}" if s.get("run_id") else ""
        self.lbl_status.configure(
            text=f"采样 {s.get('sample_rate_hz', 0):.0f} Hz · 丢包 {s.get('dropped_packets', 0)} · "
                 f"帧 {s.get('frames', 0)} · 日志 {s.get('journal_path') or '—'}"
                 f" ({s.get('journal_rows', 0)} 行){run_text}{hub_text}"
        )

    def destroy(self) -> None:
        try:
            self.monitor.stop()
        except Exception:  # noqa: BLE001
            pass
        super().destroy()


class HistoryWindow(tk.Toplevel):
    """Measurement history: every session directory, with report / folder shortcuts."""

    COLUMNS = (
        ("run_id", "会话 ID", 190),
        ("name", "名称", 120),
        ("start", "开始时间", 140),
        ("duration", "时长", 90),
        ("energy", "电量 mWh", 100),
        ("rows", "行数", 70),
        ("reason", "结束原因", 100),
    )

    def __init__(self, master: tk.Misc, session_dir: pathlib.Path) -> None:
        super().__init__(master)
        self.title("历史测量记录")
        self.geometry("980x520")
        self.configure(bg=BG)
        self._session_dir = pathlib.Path(session_dir)
        self._rows: dict[str, object] = {}

        top = tk.Frame(self, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text="历史测量记录", bg=PANEL, fg=FG,
                 font=("Microsoft YaHei UI", 11, "bold")).pack(side="left", padx=12, pady=8)
        self.lbl_dir = tk.Label(top, text="", bg=PANEL, fg=DIM, font=("Consolas", 9))
        self.lbl_dir.pack(side="left", padx=8)

        for text, cmd in (("刷新", self.refresh),
                          ("分析", self.open_analysis),
                          ("对比 A/B", self.open_compare),
                          ("查看报告", self.open_report),
                          ("打开会话目录", self.open_dir),
                          ("续航估算", self.set_battery),
                          ("删除所选会话", self.delete_session)):
            tk.Button(top, text=text, command=cmd, relief="flat", bg=LINE, fg=FG,
                      activebackground=ACCENT, padx=10, pady=3,
                      font=("Microsoft YaHei UI", 9)).pack(side="right", padx=4, pady=6)

        table = tk.Frame(self, bg=BG)
        table.pack(fill="both", expand=True, padx=10, pady=8)
        style = ttk.Style(self)
        try:
            style.theme_use("clam")  # vista/xpnative 会忽略 background，表格变白底
        except tk.TclError:
            pass
        style.configure("Hist.Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=FG, rowheight=24, borderwidth=0)
        style.map("Hist.Treeview",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", "#ffffff")])
        style.configure("Hist.Treeview.Heading", background=LINE, foreground=FG,
                        relief="flat")
        style.map("Hist.Treeview.Heading", background=[("active", ACCENT)])
        self.tree = ttk.Treeview(table, columns=[c[0] for c in self.COLUMNS],
                                 show="headings", style="Hist.Treeview", selectmode="extended")
        for key, title, width in self.COLUMNS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor="w")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda _e: self.open_analysis())

        self.lbl_footer = tk.Label(self, text="双击一行可生成/查看分析报告", bg=PANEL, fg=DIM,
                                   anchor="w", font=("Microsoft YaHei UI", 9))
        self.lbl_footer.pack(fill="x", side="bottom", ipady=4)

        self.refresh()

    # --------------------------------------------------------------- helpers
    @property
    def session_dir(self) -> pathlib.Path:
        return self._session_dir

    def selected_run(self) -> str | None:
        selection = self.tree.selection()
        return selection[0] if selection else None

    def refresh(self) -> None:
        from ...interface.history import list_sessions

        self.tree.delete(*self.tree.get_children())
        self.lbl_dir.configure(text=str(self.session_dir.resolve()))
        runs = list_sessions(self.session_dir)
        for run in runs:
            start_txt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(run.started_at))
            self.tree.insert("", "end", iid=run.run_id, values=(
                run.run_id,
                run.name,
                start_txt,
                human_duration(run.duration_s),
                f"{run.energy_mwh:.3f}",
                run.rows,
                run.end_reason,
            ))
        self.lbl_footer.configure(
            text=f"共 {len(runs)} 个会话 · 双击一行可生成/查看分析报告 · 目录 {self.session_dir}"
        )

    def open_dir(self) -> None:
        run_id = self.selected_run()
        base = self.session_dir / run_id if run_id else self.session_dir
        path = base.resolve()
        path.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606 - user initiated
            else:
                subprocess.Popen(["xdg-open", str(path)])  # noqa: S603, S607
        except Exception as exc:  # noqa: BLE001
            messagebox.showinfo("打开目录", f"{path}\n\n打开失败：{exc}")

    def open_analysis(self) -> None:
        """Run the analysis engine on the selected session and show the result."""
        from ...interface.analyze import analyze_session, render_analysis_text

        run_id = self.selected_run()
        if not run_id:
            messagebox.showinfo("分析", "请先选中一个会话")
            return
        battery = getattr(self, "_battery_mah", None)
        try:
            analysis = analyze_session(self.session_dir, run_id, battery_mah=battery)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user instead of a traceback
            messagebox.showerror("分析失败", str(exc))
            return
        if analysis is None:
            messagebox.showwarning("分析", "该会话没有可分析的采样数据")
            return
        text = render_analysis_text(analysis)
        out = self.session_dir / run_id / "analysis.md"
        try:
            out.write_text(text, encoding="utf-8")
        except OSError:
            pass
        ReportWindow(self, f"分析 · {run_id}", text)

    def open_compare(self) -> None:
        """Compare two selected sessions (A = first, B = second)."""
        from ...interface.compare import compare_sessions, render_comparison_markdown

        selected = list(self.tree.selection())
        if len(selected) != 2:
            messagebox.showinfo("对比 A/B", "请按住 Ctrl 选中两行（先选的作 A，后选的作 B）")
            return
        battery = getattr(self, "_battery_mah", None)
        try:
            result = compare_sessions(self.session_dir, selected[0], selected[1],
                                      battery_mah=battery)
        except ValueError as exc:
            messagebox.showwarning("对比失败", str(exc))
            return
        ReportWindow(self, f"对比 · {selected[0]} vs {selected[1]}",
                     render_comparison_markdown(result))

    def open_report(self) -> None:
        from ...interface.history import make_report

        run_id = self.selected_run()
        if not run_id:
            messagebox.showinfo("查看报告", "请先选中一个会话")
            return
        battery = getattr(self, "_battery_mah", None)
        result = make_report(self.session_dir, run_id, battery_mah=battery)
        if result is None:
            messagebox.showwarning("查看报告", "该会话没有可分析的采样数据（samples-*.csv 为空）")
            return
        text = result["md"].read_text(encoding="utf-8")
        ReportWindow(self, run_id, text)

    def set_battery(self) -> None:
        from tkinter import simpledialog

        value = simpledialog.askfloat("续航估算", "电池容量（mAh，留空=不算）：",
                                      parent=self, minvalue=0.0)
        if value:
            self._battery_mah = float(value)
            self.lbl_footer.configure(text=f"续航估算按 {value:.0f} mAh 计算；再看报告即可")

    def delete_session(self) -> None:
        run_id = self.selected_run()
        if not run_id:
            messagebox.showinfo("删除会话", "请先选中一个会话")
            return
        if not messagebox.askyesno("删除会话",
                                   f"删除 {run_id}？目录内所有采样数据会一并删除，不可恢复。"):
            return
        import shutil

        target = (self.session_dir / run_id).resolve()
        if target.parent != self.session_dir.resolve():
            messagebox.showerror("删除会话", "路径校验失败，已中止")
            return
        try:
            shutil.rmtree(target)
        except OSError as exc:
            messagebox.showerror("删除会话", f"删除失败：{exc}")
            return
        self.refresh()


class ReportWindow(tk.Toplevel):
    """Read-only viewer for a generated report.md."""

    def __init__(self, master: tk.Misc, run_id: str, text: str) -> None:
        super().__init__(master)
        self.title(f"测量报告 · {run_id}")
        self.geometry("860x640")
        self.configure(bg=BG)
        frame = tk.Frame(self, bg=BG)
        frame.pack(fill="both", expand=True, padx=8, pady=8)
        body = tk.Text(frame, bg=PANEL, fg=FG, insertbackground=FG, wrap="word",
                       relief="flat", font=("Consolas", 10), padx=12, pady=10)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=body.yview)
        body.configure(yscrollcommand=scroll.set)
        body.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        body.insert("1.0", text)
        body.configure(state="disabled")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    session_dir = pathlib.Path("out/sessions")
    name = ""
    port = DEFAULT_PORT
    if "--session-dir" in argv:
        session_dir = pathlib.Path(argv[argv.index("--session-dir") + 1])
    if "--name" in argv:
        name = argv[argv.index("--name") + 1]
    if "--port" in argv:
        port = int(argv[argv.index("--port") + 1])

    # 告警阈值可通过命令行覆盖（默认 5 A / 4 V / 5 s 停滞 / 8 kHz）
    from ...interface.alerting import default_rules

    over_a, under_v, stalled_s = 5.0, 4.0, 5.0
    if "--alert-over-a" in argv:
        over_a = float(argv[argv.index("--alert-over-a") + 1])
    if "--alert-under-v" in argv:
        under_v = float(argv[argv.index("--alert-under-v") + 1])
    if "--alert-stalled-s" in argv:
        stalled_s = float(argv[argv.index("--alert-stalled-s") + 1])
    rules = default_rules(over_current_a=over_a, under_voltage_v=under_v, stalled_s=stalled_s)

    # Another process already owns the device -> attach as a viewer instead of fighting
    # for the exclusive USB interface. This is the "one feed, many readers" path.
    owner = producer_pid(session_dir)
    if owner is not None and stream_available(port=port):
        config_obj = None
        source = RemoteSource(port=port)
    else:
        # 显式给了 --name 表示「这是一次新的测量」，不要被续计逻辑接管
        config_obj = MonitorConfig(session_dir=session_dir, session_name=name,
                                   resume_last=not bool(name),
                                   serve_stream=True, stream_port=port)
        source = LongRunMonitor(config_obj)

    window = MonitorWindow(source, config_obj, alert_rules=rules)
    window.protocol("WM_DELETE_WINDOW", window.destroy)
    window.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
