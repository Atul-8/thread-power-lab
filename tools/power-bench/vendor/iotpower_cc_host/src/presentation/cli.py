"""CLI entry point: list / probe / record.

Examples
--------
    python -m src.presentation.cli --list
    python -m src.presentation.cli --probe --seconds 5
    python -m src.presentation.cli --record out/test.csv --seconds 10 --decimate 10
"""

from __future__ import annotations

import argparse
import math
import pathlib
import sys
import time

from ..interface.monitor import LongRunMonitor, MonitorConfig
from ..interface.service import PowerMeter, list_devices
from ..shared.units import eng


def _print_devices() -> int:
    devices = list_devices()
    if not devices:
        print("未发现 IoT Power 设备（1209:7301）。检查数据线与 USB 口。")
        return 1
    for d in devices:
        print(f"  {d['vendor']:04x}:{d['product']:04x}  bus={d['bus']} addr={d['address']}  {d['name'] or ''}")
    return 0


def _describe(info: dict) -> str:
    gears = ", ".join(f"G{g}={a * 1000:.3f}mA" for g, a in info["gear_full_scale_a"].items())
    cal = info["calibration"]
    return (
        f"V: raw*{cal['v_slope']:.9g}*100 + {cal['v_offset']:.9g}（满量程 {info['full_scale_voltage']:.2f} V）\n"
        f"       I 档位满量程: {gears}"
    )


def _report(snap: dict) -> None:
    print(
        f"  帧={snap['frames']:<5} 采样率={snap['sample_rate_hz']:>8.0f}Hz "
        f"V={eng(snap['v_last'], 'V')} I={eng(snap['i_last'], 'A')} "
        f"P={eng(snap['p_last'], 'W')} 峰值I={eng(snap['i_max'], 'A')} "
        f"丢包={snap['dropped_packets']} 能量={snap['energy_mwh']:.4f}mWh"
    )


def _run_watch(args: argparse.Namespace) -> int:
    """Read-only viewer: attach to a running producer, do not touch the device."""
    from ..interface.stream_server import StreamClient, stream_available

    if not stream_available(port=args.port):
        print(f"[错误] 127.0.0.1:{args.port} 没有采集端在监听。先启动 GUI 或 --monitor。", file=sys.stderr)
        return 2
    client = StreamClient(port=args.port)
    print(f"[观看] 已连接到 127.0.0.1:{args.port}（只读，不影响录制）")
    last_status = 0.0
    try:
        for msg in client.messages():
            kind = msg.get("type")
            if kind == "hello":
                print(f"[协议] 采样率 {msg['sample_rate']} Hz，波形 {msg['wave_points']} 点/"
                      f"{msg['wave_interval_s'] * 1000:.0f} ms")
            elif kind == "status":
                now = time.time()
                if now - last_status < 1.0:
                    continue
                last_status = now
                m = msg.get("monitor") or {}
                print(
                    f"  V={eng(m.get('v_last'), 'V')} I={eng(m.get('i_last'), 'A')} "
                    f"P={eng(m.get('p_last'), 'W')} · 累计={m.get('energy_wh', 0):.5f} Wh "
                    f"· 时长={m.get('elapsed_s', 0):.0f}s · 中断={m.get('gaps', 0)} "
                    f"· 观看者={msg.get('clients')} · 总线丢弃={msg.get('hub', {}).get('dropped', 0)}"
                )
    except KeyboardInterrupt:
        print("\n[退出] 断开观看")
    finally:
        client.close()
    return 0


def _list_sessions(args: argparse.Namespace) -> int:
    from ..interface.history import list_sessions

    runs = list_sessions(args.session_dir)
    if not runs:
        print(f"{args.session_dir} 下还没有测量会话")
        return 1
    print(f"{'run_id':26} {'名称':16} {'开始':16} {'时长':>7} {'电量 mWh':>10} {'行数':>6}  结束原因")
    for s in runs:
        start_txt = time.strftime("%m-%d %H:%M:%S", time.localtime(s.started_at))
        print(f"{s.run_id:26} {s.name[:16]:16} {start_txt:16} {s.duration_s / 60:6.1f}m "
              f"{s.energy_mwh:10.3f} {s.rows:6d}  {s.end_reason}")
    return 0


def _report(args: argparse.Namespace) -> int:
    from ..interface.history import list_sessions, make_report

    run_id = args.report
    if run_id in ("latest", "", None):
        runs = list_sessions(args.session_dir)
        if not runs:
            print("没有可用的会话", file=sys.stderr)
            return 2
        run_id = runs[0].run_id
    result = make_report(args.session_dir, run_id, battery_mah=args.battery_mah)
    if result is None:
        print(f"找不到会话 {run_id} 或里面没有 samples-*.csv", file=sys.stderr)
        return 2
    from ..core.report import render_markdown

    print(render_markdown(result["report"], title=f"功耗测量报告 · {result['meta'].name}（{run_id}）"))
    print(f"[已写入] {result['md']}")
    print(f"[已写入] {result['csv']}")
    return 0


def _analyze(args: argparse.Namespace) -> int:
    from ..interface.analyze import analyze_session, render_analysis_text
    from ..interface.history import list_sessions

    run_id = args.analyze
    if run_id in ("latest", "", None):
        runs = list_sessions(args.session_dir)
        if not runs:
            print("没有可用的会话", file=sys.stderr)
            return 2
        run_id = runs[0].run_id
    analysis = analyze_session(args.session_dir, run_id, battery_mah=args.battery_mah)
    if analysis is None:
        print(f"找不到会话 {run_id} 或其采样数据为空", file=sys.stderr)
        return 2
    print(render_analysis_text(analysis))
    out = pathlib.Path(args.session_dir) / run_id / "analysis.md"
    out.write_text(render_analysis_text(analysis), encoding="utf-8")
    print(f"[已写入] {out}")
    return 0


def _compare(args: argparse.Namespace) -> int:
    from ..interface.compare import compare_sessions, render_comparison_markdown
    from ..interface.history import list_sessions

    runs = list_sessions(args.session_dir)
    if len(runs) < 2:
        print("至少需要两个会话才能对比", file=sys.stderr)
        return 2
    run_a, run_b = args.compare
    if run_a == "latest":
        run_a = runs[0].run_id
    if run_b == "prev":
        run_b = runs[1].run_id
    try:
        result = compare_sessions(args.session_dir, run_a, run_b, battery_mah=args.battery_mah)
    except ValueError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2
    text = render_comparison_markdown(result)
    print(text)
    out = pathlib.Path(args.session_dir) / f"compare-{run_a}-vs-{run_b}.md"
    out.write_text(text, encoding="utf-8")
    print(f"[已写入] {out}")
    return 0


def _run_monitor(args: argparse.Namespace) -> int:
    """Headless long-run mode: one session directory per measurement."""
    config = MonitorConfig(
        session_dir=pathlib.Path(args.session_dir),
        session_name=args.name,
        # 显式 --name = 新测量；否则续计上次未结束的会话
        resume_last=(not args.reset) and (not args.name),
        auto_start_ma=args.auto_start_ma,
        auto_start_hold_s=args.auto_start_hold,
        auto_stop_ma=args.auto_stop_ma,
        auto_stop_hold_s=args.auto_stop_hold,
        battery_mah=args.battery_mah,
        serve_stream=not args.no_serve,
        stream_port=args.port,
    )
    monitor = LongRunMonitor(config)
    monitor.start()
    s0 = monitor.snapshot()
    if s0.get("run_id"):
        print(f"[会话] {s0['run_id']}  ({s0['run_dir']})"
              + ("  续计上次断点" if s0.get("resumed") else ""))
    if config.auto_start_ma is not None:
        print(f"[触发] 电流 >= {config.auto_start_ma:.3f} mA 持续 {config.auto_start_hold_s:.0f}s 自动开始")
    if config.auto_stop_ma is not None:
        print(f"[触发] 电流 <  {config.auto_stop_ma:.3f} mA 持续 {config.auto_stop_hold_s:.0f}s 自动结束")

    started = time.time()
    last_report = 0.0
    try:
        while True:
            time.sleep(0.5)
            if args.seconds and (time.time() - started) >= args.seconds:
                break
            if monitor.finished:
                break
            now = time.time()
            if now - last_report < 5.0:
                continue
            last_report = now
            s = monitor.snapshot()
            if not s.get("run_id"):
                print(f"  [等待触发] I={eng(s['i_last'], 'A')} 阈值={config.auto_start_ma} mA")
                continue
            status = "采集中" if s["session_running"] else f"未连接({s['last_error'][:32]})"
            print(
                f"  [{status}] {s['run_id']} 累计={s['energy_wh']:.5f} Wh "
                f"V={eng(s['v_last'], 'V')} I={eng(s['i_last'], 'A')} P={eng(s['p_last'], 'W')} "
                f"行={s['journal_rows']} 中断={s['gaps']} {s['sample_rate_hz']:.0f}Hz "
                f"丢包={s['dropped_packets']}"
            )
    except KeyboardInterrupt:
        print("\n[停止] Ctrl+C，收尾…")
    finally:
        monitor.stop()

    s = monitor.snapshot()
    print(
        f"[会话结束] {s.get('run_id')} 原因={s.get('run_end_reason') or 'manual'} "
        f"累计={s['energy_wh']:.6f} Wh ({s['energy_mwh']:.4f} mWh) "
        f"实测={s['measured_s']:.0f}s 均功率={s['average_power_w']:.4f} W "
        f"V={s['v_min']:.3f}~{s['v_max']:.3f} "
        f"I={s['i_min'] * 1000:.3f}~{s['i_max'] * 1000:.3f} mA 中断={s['gaps']}"
    )
    if s.get("run_dir"):
        print(f"[目录] {s['run_dir']}")
        print(f"[分析] python -m src.presentation.cli --report {s['run_id']}")
    return 0


def _live(s: dict) -> None:
    """Print one live line for --probe/--monitor (the session report is separate)."""
    def finite(value: float, default: float = 0.0) -> float:
        return value if math.isfinite(value) else default

    print(
        f"[实时] V={finite(s.get('v_min', 0.0)):.3f}~{finite(s.get('v_max', 0.0)):.3f} V  "
        f"I={finite(s.get('i_min', 0.0)) * 1000:.3f}~{finite(s.get('i_max', 0.0)) * 1000:.3f} mA  "
        f"P_avg={s.get('average_power_w', 0.0) * 1000:.3f} mW  "
        f"E={s.get('energy_mwh', 0.0):.4f} mWh  样本={s.get('samples', 0)}  中断={s.get('gaps', 0)}"
    )


def _run(args: argparse.Namespace) -> int:
    meter = PowerMeter()
    try:
        meter.connect()
    except Exception as exc:  # noqa: BLE001 - transport errors are user-facing
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    try:
        info = meter.info.to_dict()
        print(f"[设备] {info['name']}")
        print(f"[标定] {_describe(info)}")

        if args.record:
            path = meter.start_recording(args.record, decimate=args.decimate)
            print(f"[记录] {path}（每 {args.decimate} 点一行）")

        meter.start()
        deadline = time.time() + args.seconds
        last_report = 0.0
        try:
            while time.time() < deadline:
                time.sleep(0.25)
                now = time.time()
                if now - last_report >= 1.0:
                    last_report = now
                    _live(meter.snapshot())
                if not meter.running:
                    print(f"[错误] 采集线程退出: {meter.error}", file=sys.stderr)
                    break
        finally:
            meter.stop()
            rows = meter.stop_recording()

        snap = meter.snapshot()
        print(
            f"[汇总] 帧={snap['frames']} 样本={snap['samples']} "
            f"平均采样率={snap['sample_rate_hz']:.0f}Hz 丢包={snap['dropped_packets']} "
            f"乱码字节={snap['desync_bytes']}\n"
            f"       V范围={snap['v_min']:.4f}~{snap['v_max']:.4f} V  "
            f"I范围={snap['i_min']:.6f}~{snap['i_max']:.6f} A  "
            f"能量={snap['energy_mwh']:.4f} mWh"
        )
        if args.record:
            print(f"[CSV] {args.record} 写入 {rows} 行")
        if snap["samples"]:
            expected = args.seconds * 10_000
            print(f"[自检] 实收样本/理论样本 = {snap['samples'] / expected:.3f}"
                  f"（10 kHz 理论 {expected:.0f} 点）")
        return 0
    finally:
        meter.close()


def main(argv: list[str] | None = None) -> int:
    # line buffering: --monitor/--watch are meant to be watched live (also when piped)
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:  # noqa: BLE001 - not fatal on exotic streams
        pass
    parser = argparse.ArgumentParser(description="合宙 IoT Power CC 上位机（自研替代官方客户端）")
    parser.add_argument("--list", action="store_true", help="列出设备")
    parser.add_argument("--probe", action="store_true", help="握手并打印标定 + 实时读数")
    parser.add_argument("--record", metavar="CSV", help="把采样写入 CSV")
    parser.add_argument("--seconds", type=float, default=5.0, help="采集时长（秒，默认 5；0=一直跑）")
    parser.add_argument("--decimate", type=int, default=10, help="CSV 抽点倍数（默认每 10 点一行）")
    parser.add_argument("--monitor", action="store_true",
                        help="长时间累计模式：一次测量=一个会话目录（积分+秒级日志+断点+自动重连）")
    parser.add_argument("--session-dir", default="out/sessions", help="会话根目录（默认 out/sessions）")
    parser.add_argument("--name", default="", help="本次会话名称（默认用时间戳）")
    parser.add_argument("--auto-start-ma", type=float, default=None,
                        help="自动开始：电流≥该值（mA）持续 --auto-start-hold 秒")
    parser.add_argument("--auto-start-hold", type=float, default=3.0)
    parser.add_argument("--auto-stop-ma", type=float, default=None,
                        help="自动结束：电流<该值（mA）持续 --auto-stop-hold 秒")
    parser.add_argument("--auto-stop-hold", type=float, default=10.0)
    parser.add_argument("--battery-mah", type=float, default=None, help="报告里按此容量估算续航")
    parser.add_argument("--reset", action="store_true", help="不续计上次会话，直接开新的")
    parser.add_argument("--sessions", action="store_true", help="列出所有测量会话")
    parser.add_argument("--report", metavar="RUN_ID", nargs="?", const="latest",
                        help="生成某个会话的分析报告（默认 latest）")
    parser.add_argument("--analyze", metavar="RUN_ID", nargs="?", const="latest",
                        help="分析某个会话（默认 latest）：周期/占空比/直方图/区间统计")
    parser.add_argument("--compare", metavar=("RUN_A", "RUN_B"), nargs=2,
                        help="对比两个会话（可用 latest / prev）")
    parser.add_argument("--watch", action="store_true",
                        help="只读观看模式：连接正在采集的进程（不占用设备），可同时开多个")
    parser.add_argument("--port", type=int, default=8766, help="观看/推流端口（默认 8766）")
    parser.add_argument("--no-serve", action="store_true",
                        help="monitor 模式下不开放观看端口（默认开放 127.0.0.1:8766）")
    # `ctl` 子命令有自己的参数集，交给 ctl 模块处理（供自动化脚本调用）
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "ctl":
        from .ctl import main as ctl_main

        return ctl_main(raw[1:])

    args = parser.parse_args(argv)

    if args.list:
        return _print_devices()
    if args.sessions:
        return _list_sessions(args)
    if args.report is not None:
        return _report(args)
    if args.analyze is not None:
        return _analyze(args)
    if args.compare:
        return _compare(args)
    if args.watch:
        return _run_watch(args)
    if args.monitor:
        return _run_monitor(args)
    if not args.probe and not args.record:
        parser.print_help()
        return 0
    return _run(args)


if __name__ == "__main__":
    raise SystemExit(main())
