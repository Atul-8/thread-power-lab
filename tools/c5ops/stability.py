#!/usr/bin/env python3
"""C5 USB presence stability probe: distinguishes a crash-looping firmware
(fast USB re-enumeration churn) from a healthy running one.

Usage: python tools/c5ops/stability.py [--seconds 30]
Prints present/absent/transitions counts and a verdict.
"""
from __future__ import annotations

import argparse
import time

import pythoncom  # noqa: F401
from win32com.client import GetObject


def esp_present(wmi) -> bool:
    for d in wmi.InstancesOf("Win32_PnPEntity"):
        if "VID_303A" in (d.DeviceID or "") and "COM" in (d.Name or ""):
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=30)
    args = ap.parse_args()
    wmi = GetObject("winmgmts:\\\\.\\root\\cimv2")
    present = absent = transitions = 0
    last = None
    deadline = time.time() + args.seconds
    while time.time() < deadline:
        found = esp_present(wmi)
        if found:
            present += 1
        else:
            absent += 1
        if last is not None and found != last:
            transitions += 1
        last = found
        time.sleep(1)
    print(f"present={present} absent={absent} transitions={transitions} ({args.seconds}s @1s)")
    if absent == 0:
        print("verdict: STABLE")
        return 0
    if transitions >= 3:
        print("verdict: CRASH_LOOP_SUSPECT")
        return 1
    print("verdict: AMBIGUOUS")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
