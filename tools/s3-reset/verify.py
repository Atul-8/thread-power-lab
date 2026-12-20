"""S3 controller smoke test: ping -> pulse RESET -> watch the C5 port re-enumerate.

Bench ports (2026-12-14): S3 controller COM34 (USB Serial/JTAG REPL), C5 DUT COM56, UART0 log COM76.
"""
import argparse
import time

import serial
from serial.tools import list_ports

parser = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--port", default="COM34", help="S3 controller port (default: %(default)s)")
parser.add_argument("--c5-port", default="COM56", help="C5 port watched across the reset")
args = parser.parse_args()

LOG = []


def ports_now():
    return sorted(p.device for p in list_ports.comports())


def pump(dur):
    end = time.time() + dur
    while time.time() < end:
        data = ser.read(512)
        if data:
            LOG.append((time.time(), data))


def watch(dur, needle):
    gone = False
    end = time.time() + dur
    while time.time() < end:
        data = ser.read(512)
        if data:
            LOG.append((time.time(), data))
        p = ports_now()
        if needle not in p and not gone:
            gone = True
            LOG.append((time.time(), f"<<< {needle} disappeared >>>".encode()))
        elif gone and needle in p:
            LOG.append((time.time(), f"<<< {needle} re-appeared >>>".encode()))
            return
    if not gone:
        LOG.append((time.time(), f"<<< {needle} unchanged during watch >>>".encode()))


ser = serial.Serial(args.port, 115200, timeout=0.2)
ser.dtr = False
ser.rts = False
t0 = time.time()
print(f"opened {args.port} dtr={ser.dtr} rts={ser.rts}")
print(f"ports before: {ports_now()}")

pump(3)
ser.write(b"ping\r\n")
pump(3)
ser.write(b"reset\r\n")
watch(12, args.c5_port)
print(f"ports after: {ports_now()}")

ser.write(b"ping\r\n")
pump(3)
ser.close()

for t, d in LOG:
    print(f"[{t - t0:7.2f}s] {d.decode(errors='replace')}", end="" if d.endswith(b"\n") else "\n")
