"""Local desktop GUI (Tkinter, no extra dependencies) for the IoT Power CC.

Layout: toolbar (connect / window / record), six headline numbers, two live canvases
(voltage + current, min/max envelope so short spikes stay visible) and a status bar.

Run:  python -m src.presentation.gui.app     (or run.bat)
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any

import numpy as np

from ...interface.service import PowerMeter
from ...shared import constants as C

BG = "#0d1117"
PANEL = "#161b22"
LINE = "#21262d"
FG = "#e6edf3"
DIM = "#8b949e"
ACCENT = "#2f81f7"
VOLT = "#ffd166"
CURR = "#4cc9f0"
OK = "#3fb950"
BAD = "#f85149"

MAX_POINTS = 1200
UI_INTERVAL_MS = 100
WINDOWS = [(0.1, "100 ms"), (1.0, "1 s"), (5.0, "5 s"), (10.0, "10 s")]


def eng(value: float | None, unit: str, digits: int = 3) -> str:
    """SI-prefixed text, e.g. ``4.896 V`` / ``458.062 mA``."""
    if value is None:
        return "—"
    if isinstance(value, float) and value != value:
        return "—"
    if value == 0:
        return f"0 {unit}"
    for scale, prefix in ((1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p")):
        if abs(value) >= scale:
            return f"{value / scale:.{digits}f} {prefix}{unit}"
    return f"{value:.3e} {unit}"


def decimate(voltage: np.ndarray, current: np.ndarray, max_points: int = MAX_POINTS):
    """Bucket the window keeping per-bucket min/max, so peaks never disappear.

    Returns ``(v_mid, i_mid, v_lo, v_hi, i_lo, i_hi)``.
    """
    n = voltage.size
    if n <= max_points:
        return voltage, current, voltage, voltage, current, current
    edges = np.linspace(0, n, max_points + 1).astype(int)
    v_lo = np.minimum.reduceat(voltage, edges[:-1])
    v_hi = np.maximum.reduceat(voltage, edges[:-1])
    i_lo = np.minimum.reduceat(current, edges[:-1])
    i_hi = np.maximum.reduceat(current, edges[:-1])
    return (v_lo + v_hi) / 2, (i_lo + i_hi) / 2, v_lo, v_hi, i_lo, i_hi


class WaveCanvas(tk.Canvas):
    """Scrolling waveform: grid + min/max band + centre line + axis labels."""

    def __init__(self, master: tk.Misc, color: str, title: str, unit: str) -> None:
        super().__init__(master, bg=PANEL, highlightthickness=0, height=200)
        self.color = color
        self.title = title
        self.unit = unit

    def render(self, mid: np.ndarray, lo: np.ndarray, hi: np.ndarray, span_text: str) -> None:
        self.delete("all")
        width = max(self.winfo_width(), 10)
        height = max(self.winfo_height(), 10)
        pad_top, pad_bottom = 30, 20
        plot_h = height - pad_top - pad_bottom

        if mid.size == 0:
            self.create_text(10, pad_top, anchor="nw", fill=DIM, text=f"{self.title} 等待数据…")
            return

        lo_v, hi_v = float(lo.min()), float(hi.max())
        if not np.isfinite(lo_v) or not np.isfinite(hi_v):
            return
        if hi_v - lo_v < 1e-12:
            lo_v, hi_v = lo_v - 1e-9, hi_v + 1e-9
        margin = (hi_v - lo_v) * 0.12
        lo_v -= margin
        hi_v += margin

        def x(idx: int) -> float:
            return 4 + idx / max(1, mid.size - 1) * (width - 8)

        def y(val: float) -> float:
            return pad_top + (1 - (val - lo_v) / (hi_v - lo_v)) * plot_h

        for g in range(5):
            gy = pad_top + g / 4 * plot_h
            self.create_line(4, gy, width - 4, gy, fill=LINE)

        band: list[float] = []
        for idx in range(mid.size):
            band.extend((x(idx), y(hi[idx])))
        for idx in range(mid.size - 1, -1, -1):
            band.extend((x(idx), y(lo[idx])))
        self.create_polygon(band, fill="#2a2f3a", outline="")

        line: list[float] = []
        for idx in range(mid.size):
            line.extend((x(idx), y(mid[idx])))
        self.create_line(line, fill=self.color, width=2)

        self.create_text(8, 6, anchor="nw", fill=self.color, text=self.title,
                         font=("Microsoft YaHei UI", 10, "bold"))
        self.create_text(width - 8, 6, anchor="ne", fill=DIM,
                         text=f"{eng(hi_v, self.unit)} ↑", font=("Consolas", 9))
        self.create_text(8, height - 4, anchor="sw", fill=DIM,
                         text=f"{eng(lo_v, self.unit)} ↓", font=("Consolas", 9))
        self.create_text(width - 8, height - 4, anchor="se", fill=DIM, text=span_text,
                         font=("Consolas", 9))


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("IoT Power CC 上位机")
        self.geometry("1220x860")
        self.minsize(900, 640)
        self.configure(bg=BG)

        self.meter: PowerMeter | None = None
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.window_s = 1.0
        self.connected = False
        self._build_ui()
        self.after(200, self._auto_connect)
        self.after(UI_INTERVAL_MS, self._tick)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        bar = tk.Frame(self, bg=PANEL, height=52)
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)

        self.lbl_state = tk.Label(bar, text="未连接", bg=PANEL, fg=BAD,
                                  font=("Microsoft YaHei UI", 11, "bold"))
        self.lbl_state.pack(side="left", padx=(14, 8), pady=12)
        self.lbl_device = tk.Label(bar, text="1209:7301", bg=PANEL, fg=DIM,
                                   font=("Microsoft YaHei UI", 10))
        self.lbl_device.pack(side="left", padx=(0, 18))

        self.btn_connect = tk.Button(bar, text="连接设备", command=self.toggle_connection,
                                     bg=ACCENT, fg="white", relief="flat", padx=14, pady=4,
                                     activebackground=ACCENT, font=("Microsoft YaHei UI", 10))
        self.btn_connect.pack(side="left")
        self.btn_record = tk.Button(bar, text="开始录制", command=self.toggle_recording,
                                    bg=PANEL, fg=FG, relief="flat", padx=14, pady=4,
                                    activebackground=LINE, font=("Microsoft YaHei UI", 10),
                                    state="disabled")
        self.btn_record.pack(side="left", padx=8)

        self.lbl_record = tk.Label(bar, text="未录制", bg=PANEL, fg=DIM,
                                   font=("Microsoft YaHei UI", 9))
        self.lbl_record.pack(side="left", padx=6)

        seg = tk.Frame(bar, bg=PANEL)
        seg.pack(side="right", padx=14)
        self.seg_buttons: dict[float, tk.Button] = {}
        for seconds, label in WINDOWS:
            btn = tk.Button(seg, text=label, relief="flat", padx=10, pady=2,
                            bg=ACCENT if seconds == self.window_s else LINE, fg="white",
                            font=("Microsoft YaHei UI", 9),
                            command=lambda s=seconds: self.set_window(s))
            btn.pack(side="left", padx=2)
            self.seg_buttons[seconds] = btn

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        cards = tk.Frame(body, bg=BG)
        cards.pack(fill="x")
        self.cards: dict[str, tk.Label] = {}
        specs = [("v", "电压", "V"), ("i", "电流", "A"), ("p", "功率", "W"),
                 ("ipk", "峰值电流", "A"), ("e", "累计能量", "Wh"), ("rate", "采样率", "Hz")]
        for key, title, unit in specs:
            cell = tk.Frame(cards, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
            cell.pack(side="left", fill="both", expand=True, padx=3)
            tk.Label(cell, text=f"{title} / {unit}", bg=PANEL, fg=DIM,
                     font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=10, pady=(8, 0))
            value = tk.Label(cell, text="—", bg=PANEL, fg=FG, font=("Consolas", 18))
            value.pack(anchor="w", padx=10, pady=(0, 8))
            self.cards[key] = value

        self.canvas_v = WaveCanvas(body, VOLT, "电压 V", "V")
        self.canvas_v.pack(fill="both", expand=True, pady=(12, 6))
        self.canvas_i = WaveCanvas(body, CURR, "电流 I", "A")
        self.canvas_i.pack(fill="both", expand=True, pady=(0, 6))

        self.lbl_status = tk.Label(self, text="就绪", bg=PANEL, fg=DIM, anchor="w",
                                   font=("Microsoft YaHei UI", 9))
        self.lbl_status.pack(fill="x", side="bottom", ipady=4)

    # -------------------------------------------------------------- actions
    def set_window(self, seconds: float) -> None:
        self.window_s = seconds
        for secs, btn in self.seg_buttons.items():
            btn.configure(bg=ACCENT if secs == seconds else LINE)

    def _auto_connect(self) -> None:
        threading.Thread(target=self._connect_worker, daemon=True).start()

    def _connect_worker(self) -> None:
        meter = PowerMeter()
        try:
            meter.connect()
            meter.start()
        except Exception as exc:  # noqa: BLE001 - surfaced in the status bar
            try:
                meter.close()
            except Exception:  # noqa: BLE001
                pass
            self.events.put(("error", exc))
            return
        self.meter = meter
        self.events.put(("connected", meter.info.to_dict() if meter.info else {}))

    def toggle_connection(self) -> None:
        if self.connected:
            self.disconnect()
        else:
            self.lbl_status.configure(text="正在连接…")
            self.btn_connect.configure(state="disabled")
            self._auto_connect()

    def disconnect(self) -> None:
        meter, self.meter = self.meter, None
        self.connected = False
        if meter is not None:
            threading.Thread(target=meter.close, daemon=True).start()
        self.lbl_state.configure(text="未连接", fg=BAD)
        self.btn_connect.configure(text="连接设备", bg=ACCENT, state="normal")
        self.btn_record.configure(state="disabled")
        self.lbl_status.configure(text="已断开")

    def toggle_recording(self) -> None:
        if self.meter is None:
            return
        if self.btn_record.cget("text") == "开始录制":
            self._default_dir().mkdir(parents=True, exist_ok=True)
            path = filedialog.asksaveasfilename(
                title="保存 CSV", defaultextension=".csv",
                initialfile=time.strftime("iotpower-%Y%m%d-%H%M%S.csv"),
                initialdir=str(self._default_dir()),
            )
            if not path:
                return
            try:
                self.meter.start_recording(path, decimate=10)
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("录制失败", str(exc))
                return
            self.btn_record.configure(text="停止录制", bg=OK)
            self.lbl_record.configure(text=f"录制中 → {path}")
        else:
            rows = self.meter.stop_recording()
            self.btn_record.configure(text="开始录制", bg=PANEL)
            self.lbl_record.configure(text=f"已停止，{rows} 行")

    @staticmethod
    def _default_dir():
        import pathlib

        return pathlib.Path.cwd() / "out"

    # ----------------------------------------------------------------- loop
    def _handle_events(self) -> None:
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                return
            if kind == "connected":
                self.connected = True
                self.lbl_state.configure(text="已连接", fg=OK)
                name = (payload or {}).get("name") or "IoT Power CC"
                self.lbl_device.configure(text=name)
                self.btn_connect.configure(text="断开", bg=PANEL, state="normal")
                self.btn_record.configure(state="normal")
                self.lbl_status.configure(text="采集运行中 · 10 kHz")
            elif kind == "error":
                text = str(payload)
                self.lbl_status.configure(text=f"连接失败：{text.splitlines()[0]}")
                self.btn_connect.configure(state="normal")
                if "独占" in text or "Access denied" in text:
                    messagebox.showwarning("设备被占用", text)

    def _tick(self) -> None:
        try:
            self._handle_events()
            if self.meter is not None and self.meter.running:
                voltage, current = self.meter.window(self.window_s)
                stats = self.meter.snapshot()
                self._update_cards(stats)
                v_mid, i_mid, v_lo, v_hi, i_lo, i_hi = decimate(voltage, current)
                span = f"{self.window_s:g} s"
                self.canvas_v.render(v_mid, v_lo, v_hi, span)
                self.canvas_i.render(i_mid, i_lo, i_hi, span)
                if self.btn_record.cget("text") == "停止录制":
                    self.lbl_record.configure(text=f"录制中 · {self.meter.recording_rows} 行")
            elif self.meter is not None:
                self.lbl_status.configure(text=f"采集停止：{self.meter.error}")
        finally:
            self.after(UI_INTERVAL_MS, self._tick)

    def _update_cards(self, stats: dict[str, Any]) -> None:
        self.cards["v"].configure(text=eng(stats.get("v_last"), "V"), fg=VOLT)
        self.cards["i"].configure(text=eng(stats.get("i_last"), "A"), fg=CURR)
        self.cards["p"].configure(text=eng(stats.get("p_last"), "W"))
        self.cards["ipk"].configure(text=eng(stats.get("i_max"), "A"))
        self.cards["e"].configure(text=eng((stats.get("energy_mwh") or 0) / 1000, "Wh"))
        rate = stats.get("sample_rate_hz") or 0
        self.cards["rate"].configure(text=f"{rate:.0f}")
        self.lbl_status.configure(
            text=f"采样 {rate:.0f} Hz · 丢包 {stats.get('dropped_packets', 0)} 帧 · "
                 f"乱码 {stats.get('desync_bytes', 0)} 字节"
        )

    def destroy(self) -> None:
        meter, self.meter = self.meter, None
        if meter is not None:
            try:
                meter.close()
            except Exception:  # noqa: BLE001
                pass
        super().destroy()


def main() -> None:
    App().mainloop()


if __name__ == "__main__":
    main()
