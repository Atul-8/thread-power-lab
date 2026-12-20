import argparse
import time

import serial

parser = argparse.ArgumentParser()
parser.add_argument("--port", default="COM34", help="S3 controller port (default: %(default)s)")
args = parser.parse_args()


def pump(ser, dur):
    end = time.time() + dur
    while time.time() < end:
        d = ser.read(512)
        if d:
            print(d.decode(errors="replace"), end="")


ser = serial.Serial(args.port, 115200, timeout=0.2)
ser.dtr = False
ser.rts = False
print(f"--- open {args.port} (S3 reboots), wait for REPL ---")
pump(ser, 3.0)
for cmd in ("hold 1", "reset"):
    print(f"\n--- send: {cmd} ---")
    ser.write((cmd + "\r\n").encode())
    pump(ser, 1.5)
ser.close()
print(f"\n--- {args.port} closed, P1 stays low on S3 ---")
