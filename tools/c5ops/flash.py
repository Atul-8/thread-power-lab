#!/usr/bin/env python3
"""C5 flash driver: reads a build dir's flash_args and writes the images.

Works with any firmware layout (ESPHome or esp-matter) because offsets and file names come
from the build dir's own flash_args, not from a hardcoded table.

Two drive paths:
  * S3 controller present (default COM34, USB Serial/JTAG REPL): hold BOOT -> reset -> probe ->
    write -> release -> reset. The one-shot equivalent of that manual sequence is `dl` (pull BOOT,
    pulse RESET, auto-release), e.g. `--s3-cmd "dl 1500"`.
  * no S3: plain esptool with USB-Serial/JTAG reset (--before usb-reset).

Bench ports (2026-12-14): S3 COM34, C5 DUT COM56, C5 UART0 log COM76. Both are overridable:
`--s3-port` / `--port` or the C5_S3_PORT / C5_PORT environment variables.

Usage:
  python tools/c5ops/flash.py --image-dir experiments/matter-s1-no-sleep/build61
  python tools/c5ops/flash.py --image-dir <dir> --erase        # cross-firmware swap
  python tools/c5ops/flash.py --probe                          # chip-id only
  python tools/c5ops/flash.py --s3-cmd "hold 1"                # raw S3 command
  python tools/c5ops/flash.py --s3-cmd "dl 1500"               # one-shot download mode
"""
from __future__ import annotations

import os

import argparse
import subprocess
import sys
import time
from pathlib import Path

COM4 = os.environ.get("C5_PORT", "COM56")  # C5 DUT on the current bench
S3_PORT = os.environ.get("C5_S3_PORT", "COM34")  # S3 controller, USB Serial/JTAG REPL


def s3_command(cmd: str, port: str = S3_PORT, timeout: float = 2.0) -> str:
    import serial

    with serial.Serial() as ser:
        ser.port = port
        ser.baudrate = 115200
        ser.timeout = timeout
        ser.dtr = False
        ser.rts = False
        ser.open()
        time.sleep(0.3)
        ser.read(4096)
        ser.write((cmd + "\r\n").encode())
        time.sleep(1.2)
        return ser.read(4096).decode(errors="replace")


def s3_available(port: str = S3_PORT) -> bool:
    try:
        import serial

        with serial.Serial() as ser:
            ser.port = port
            ser.open()
        return True
    except Exception:
        return False


def parse_flash_args(path: Path) -> tuple[dict[str, str], list[tuple[str, Path]]]:
    flags: dict[str, str] = {}
    images: list[tuple[str, Path]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("--"):
            tokens = line.split()
            for index in range(0, len(tokens) - 1, 2):
                if tokens[index].startswith("--"):
                    flags[tokens[index].replace("_", "-")] = tokens[index + 1]
            continue
        parts = line.replace(",", " ").replace("@", " ").split()
        if len(parts) < 2:
            continue
        first, second = parts[0], parts[1]
        if first.lower().startswith("0x"):
            images.append((first, path.parent / second))
        elif second.lower().startswith("0x"):
            images.append((second, path.parent / first))
    return flags, images


def flush_serial(port: str) -> None:
    """Drain whatever the previous session left in the CDC so esptool starts clean."""
    try:
        import serial

        with serial.Serial() as ser:
            ser.port = port
            ser.baudrate = 115200
            ser.timeout = 0.2
            ser.dtr = False
            ser.rts = False
            ser.open()
            ser.read(65536)
    except Exception as exc:
        print(f"flush {port}: {type(exc).__name__}")


def esptool(before: str, after: str, sub: str, args: list[str], port: str = COM4,
            timeout: float = 300.0, no_stub: bool = False) -> tuple[int, str]:
    command = ["python", "-m", "esptool", "--chip", "esp32c5", "-p", port, "-b", "115200"]
    if no_stub:
        command.append("--no-stub")
    command += ["--before", before, "--after", after, sub, *args]
    proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or ""))[-600:]


def probe(port: str, attempts: int = 4, settle_s: float = 6.0) -> bool:
    for attempt in range(1, attempts + 1):
        code, out = esptool("usb-reset", "watchdog-reset", "chip-id", [], port=port)
        if "ESP32-C5" in out:
            print(f"probe {attempt}/{attempts}: ESP32-C5 OK")
            return True
        print(f"probe {attempt}/{attempts}: {out.strip().splitlines()[-1] if out.strip() else 'no output'}")
        time.sleep(settle_s)
    return False


def flash(image_dir: Path, erase: bool, use_s3: bool, port: str = COM4) -> int:
    flash_args = image_dir / "flash_args"
    if not flash_args.is_file():
        print(f"FATAL: no flash_args in {image_dir}")
        return 2
    flags, images = parse_flash_args(flash_args)
    missing = [str(path) for _, path in images if not path.is_file()]
    if missing or not images:
        print(f"FATAL: images missing in {image_dir}: {missing or 'no image lines'}")
        return 2
    print("plan: " + " ".join(f"{offset}:{path.name}" for offset, path in images))
    if flags:
        print("flags: " + " ".join(f"{key} {value}" for key, value in flags.items()))

    if use_s3:
        print("== s3: hold 1 ==", s3_command("hold 1").strip()[-80:])
        print("== s3: reset ==", s3_command("reset").strip()[-80:])
        time.sleep(12)
    if not probe(port):
        print("PROBE_FAILED — device did not answer on " + port)
        if use_s3:
            print("hint: S3 `dl 1500` (or `hold 1` + `reset`) forces ROM download mode; "
                  "`boot` keeps BOOT low until `rel 1`")
            print("== s3: rel 1 ==", s3_command("rel 1").strip()[-80:])
        return 1

    if erase:
        # Same lesson as the write ladder: a firmware streaming the USB CDC breaks the stub, so
        # fall back to the ROM loader before giving up.
        for no_stub in (False, True):
            code, out = esptool("usb-reset", "no-reset", "erase-flash", [], port=port,
                                no_stub=no_stub)
            print(f"erase rc={code} (no_stub={no_stub}): "
                  f"{'OK' if code == 0 else out.strip()[-160:]}")
            if code == 0:
                break
        if code != 0:
            return 1

    write_args: list[str] = []
    for key, value in flags.items():
        write_args += [key, value]
    for offset, path in images:
        write_args += [offset, str(path)]

    # A CDC that was left streaming (or a stale stub) shows up as "Write timeout": flush the
    # port and, if the no-reset write still fails, re-enter the bootloader via USB-JTAG.
    # Proven ladder on this bench: firmware that keeps streaming the USB CDC breaks the
    # stub handshake, so the last resorts write through the ROM loader with --no-stub.
    plans = [
        ("usb-reset", "no-reset", False),
        ("no-reset", "no-reset", False),
        ("usb-reset", "no-reset", True),
        ("usb-reset", "watchdog-reset", True),
    ]
    verified = False
    code = 1
    for attempt, (before, after, no_stub) in enumerate(plans, start=1):
        flush_serial(port)
        if attempt > 1:
            time.sleep(2)
        code, out = esptool(before, after, "write-flash", write_args, port=port, timeout=900.0,
                            no_stub=no_stub)
        verified = "Hash of data verified" in out
        print(f"write attempt {attempt} ({before}/{after} no_stub={no_stub}) "
              f"rc={code} verified={verified}")
        if code == 0 and verified:
            break
        if attempt < len(plans):
            print("  retry: " + out.strip().splitlines()[-1][:160] if out.strip() else "  retry")
    if not verified:
        print(out.strip()[-400:])
    if use_s3:
        print("== s3: rel 1 ==", s3_command("rel 1").strip()[-80:])
        time.sleep(1)
        print("== s3: reset ==", s3_command("reset").strip()[-80:])
    return 0 if code == 0 and verified else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--image-dir", type=Path)
    parser.add_argument("--erase", action="store_true", help="erase-flash before writing (cross-firmware swap)")
    parser.add_argument("--probe", action="store_true", help="chip-id only")
    parser.add_argument("--s3-cmd", help="send one S3 command and exit (ping/map/hold/rel/reset/boot/dl)")
    parser.add_argument("--no-s3", action="store_true", help="force the USB-JTAG reset path")
    parser.add_argument("--s3-port", default=S3_PORT, help="S3 controller port (default: %(default)s)")
    parser.add_argument("--port", default=COM4, help="C5 DUT port (default: %(default)s)")
    args = parser.parse_args(argv)

    if args.s3_cmd:
        print(s3_command(args.s3_cmd, args.s3_port))
        return 0
    if args.probe:
        return 0 if probe(args.port) else 1
    if not args.image_dir:
        parser.error("--image-dir is required unless --probe/--s3-cmd")
    use_s3 = (not args.no_s3) and s3_available(args.s3_port)
    print(f"drive: {'S3 controller on ' + args.s3_port if use_s3 else 'USB-JTAG reset (no S3)'}")
    return flash(args.image_dir, args.erase, use_s3, args.port)


if __name__ == "__main__":
    sys.exit(main())
