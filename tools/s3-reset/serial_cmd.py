import argparse
import time

import serial

parser = argparse.ArgumentParser()
parser.add_argument("--port", default="COM34", help="S3 controller port (default: %(default)s)")
parser.add_argument("cmd", nargs=argparse.REMAINDER)
args = parser.parse_args()


def pump(ser, dur):
    end = time.time() + dur
    out = []
    while time.time() < end:
        d = ser.read(512)
        if d:
            out.append(d)
    return out


cmd = " ".join(args.cmd)
ser = serial.Serial(args.port, 115200, timeout=0.2)
ser.dtr = False
ser.rts = False
for chunk in pump(ser, 3.0):
    print(chunk.decode(errors="replace"), end="")
ser.write((cmd + "\r\n").encode())
for chunk in pump(ser, 3.0):
    print(chunk.decode(errors="replace"), end="")
ser.close()
