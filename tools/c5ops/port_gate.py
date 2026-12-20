#!/usr/bin/env python3
"""Write a marker file so long-running jobs (drain threads, watchers) can
pause/resume around esptool calls that need the COM port free.

Usage: python tools/c5ops/port_gate.py lock|unlock
"""
from __future__ import annotations

import os
import sys

GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".tmp_drain_pause")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action == "lock":
        open(GATE, "w").close()
        print("locked (drain paused)")
    elif action == "unlock":
        if os.path.exists(GATE):
            os.remove(GATE)
        print("unlocked (drain resumed)")
    else:
        print("usage: port_gate.py lock|unlock")
