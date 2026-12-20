"""UART0 log monitor with auto-reconnect.

Historical name: on the old bench this file watched the DUT's own USB port (COM4). A sleepy
firmware powers that PHY down, so the log now comes from the C5 UART0 TX on the CH343 bridge
(COM76). The name is kept for grep continuity; use --port to watch something else.
"""
import argparse
import time

import serial

parser = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--port", default="COM76", help="log port (default: %(default)s)")
parser.add_argument("--seconds", type=float, default=90.0)
args = parser.parse_args()


def open_retry(port, baud, tries=20):
    last = None
    for _ in range(tries):
        try:
            ser = serial.Serial(port, baud, timeout=0.2)
            ser.dtr = False
            ser.rts = False
            return ser
        except serial.SerialException as e:
            last = e
            time.sleep(0.4)
    raise RuntimeError(f"cannot open {port}: {last}")


ser = open_retry(args.port, 115200)
print(f"--- {args.port} open, listening {args.seconds:.0f}s with auto-reconnect ---")
end = time.time() + args.seconds
drops = 0
while time.time() < end:
    try:
        d = ser.read(4096)
        if d:
            print(d.decode(errors="replace"), end="")
    except serial.SerialException:
        drops += 1
        print(f"\n<<< {args.port} dropped (#{drops}) at {time.time():.1f}, reconnecting... >>>")
        ser.close()
        ser = open_retry(args.port, 115200)
        print(f"<<< {args.port} reopened >>>\n")
ser.close()
print(f"\n--- listen done, drops={drops} ---")
