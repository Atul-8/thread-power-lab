import argparse
import time

from serial.tools import list_ports

parser = argparse.ArgumentParser()
parser.add_argument("--port", default="COM56", help="port to watch (default: C5 %(default)s)")
parser.add_argument("--seconds", type=float, default=60.0)
args = parser.parse_args()


def ports_now():
    return sorted(p.device for p in list_ports.comports())


polls = int(args.seconds // 2)
print(f"watching {args.port} presence for {args.seconds:.0f}s (2s interval)")
gone = 0
for i in range(polls):
    p = ports_now()
    ok = args.port in p
    if not ok:
        gone += 1
    print(f"[{i * 2:3d}s] {args.port} {'present' if ok else 'MISSING'} ports={p}")
    time.sleep(2)
print(f"done: missing_polls={gone}/{polls}")
