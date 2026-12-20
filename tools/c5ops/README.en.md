# c5ops — C5 flashing/reset/diagnostics toolkit (via the S3 BOOT/RESET controller)

> Dependencies: pyserial, pywin32 (stability).
> Ports (measured 2026-12-14): S3 controller **COM34** (XIAO ESP32-S3 native USB, REPL over USB-Serial/JTAG);
> C5 DUT **COM56**; C5 UART0 log **COM76** (CH343, unidirectional). Ports can be overridden with `--s3-port` / `--port`
> or the environment variables `C5_S3_PORT` / `C5_PORT`.

## S3 controller command set (`tools/s3-reset` firmware, verified working)

```
ping                 # -> pong + current mapping
map <p1> <p2>        # establish/reset GPIO mapping
hold <1|2>           # pull the corresponding pin low
rel <1|2>            # release the corresponding pin
reset                # RESET pulse 150 ms
boot                 # pull BOOT low + pulse RESET; keep BOOT low, rel 1 after esptool connects
dl [ms]              # one command to enter download mode and auto-release (default 1500 ms)
```

Startup banner: `OK s3-reset ready p1=GPIO1(D0) p2=GPIO2(D1)`.
Wiring: S3 **D0 = GPIO1 → C5 BOOT** (active-low); S3 **D1 = GPIO2 → C5 RESET/EN** (active-low).

## flash.py — S3-sequence flashing (timing validated in all-night runs)

```
python tools/c5ops/flash.py --image-dir experiments/esphome-s1-no-sleep/build [--erase] [--drain]
python tools/c5ops/flash.py --s3-cmd dl 1500      # one-command entry into download mode (BOOT low + RESET pulse, auto-release)
python tools/c5ops/flash.py --s3-cmd reset        # send a single S3 command
python tools/c5ops/flash.py --s3-cmd "hold 1"
python tools/c5ops/flash.py --s3-cmd "boot"       # keep BOOT low; manually rel 1 after flashing
```

Timing: dl 1500 (equivalent to hold 1 → reset) → usb-reset probe (probe through running firmware) → settle 8s → no-reset erase/write → rel 1 → reset.
- For manual step-by-step operation, use `hold 1` + `reset`; when BOOT must stay held low while waiting for the esptool handshake, use `boot` + `rel 1`.
- `--drain`: required when the current firmware is streaming USJ logs (time-sliced draining prevents CDC stalls; it yields automatically before esptool is invoked)
- `--erase`: required when flashing different firmware
- Offsets are fixed to the ESPHome layout 0x2000/0x8000/0x9000/0x10000; Matter firmware uses 0xc000/0x1d000/0x20000 and must follow its own flash_args
- esptool v5.6: `--after no-reset` uses a hyphen; global arguments must come before the subcommand

## stability.py — USB stability probe (distinguish crash loop vs. healthy operation)

```
python tools/c5ops/stability.py --seconds 30
```
verdict: STABLE (absent=0) / CRASH_LOOP_SUSPECT (transitions≥3) / AMBIGUOUS.

## port_gate.py — drain-thread pause gate (when esptool needs exclusive access to COM56)

```
python tools/c5ops/port_gate.py lock|unlock
```
