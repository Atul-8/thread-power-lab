# IoT Power CC communication protocol (custom decoding notes)

> Basis: real-device packet captures on this machine (unit `CC-7A5DC6A10`, firmware USB 1.0, version bytes reported by the device calibration frame `01 08`),
> 2026-12-06, reproduced under Windows 10 22H2 + WinUSB. Every field in this document comes from bytes actually read on this machine;
> community documentation is used only for cross-checking (see “References and differences” at the end).

## 1. Physical layer

| Item | Value |
| --- | --- |
| VID:PID | `0x1209:0x7301` (assigned by pid.codes) |
| Device name | `IotPower-cc` (PnP FriendlyName / product string) |
| Driver | Windows built-in WinUSB (`oem19.inf` = winusbcompat, service `WINUSB`) |
| Configuration/interface | 1 configuration, 1 interface (class `0xFF` vendor-specific), no CDC |
| Endpoints | Bulk IN `0x81`, Bulk OUT `0x02`, `wMaxPacketSize = 64` |
| Power supply | Bus-powered, 200 mA |
| Open method | WinUSB **exclusive**: when any other process (official client / `iot-power-cc-monitor.exe`) holds it, `CreateFile` returns `Access denied (5)`, **even with administrator privileges** |

## 2. Frame encapsulation

Device → host:

```
AA 55           frame header (fixed 2 bytes)
LL LL           full frame length u16 LE (including frame header and trailer)
K1 K2           type u16 LE
...             payload
0A 0D           frame trailer (fixed 2 bytes)
```

Host → device:

```
55 AA 40 KK     frame header + type byte
...             payload
00 ...          zero-padded to 64 bytes
0A 0D           frame trailer
```

A USB transfer block is **not** a frame boundary: a single `read()` may start in the middle of a frame, may contain 1.5 frames, or may have a sample frame immediately following a status frame,
so parsing must resynchronize on the frame header / length / trailer (this repository's `src/core/frames.py`).

## 3. Sample frame (3212 bytes, type `0x0401`)

| Offset | Length | Content |
| --- | --- | --- |
| 0 | 2 | `AA 55` |
| 2 | 2 | `8C 0C` = 3212 (LE) |
| 4 | 2 | `01 04` = type 0x0401 |
| 6 | 3200 | 800 groups: raw voltage `u16 LE`, raw current `u16 LE` |
| 3206 | 4 | Packet sequence number `u32 LE` (increments by 1 per frame, used for dropped-packet detection) |
| 3210 | 2 | `0A 0D` |

Rate: **800 points/frame, 10 frames/s = 10 kHz**. Measured: 64 frames / 51200 points received in 5 s (including buffering during the handshake); steady state 9981–10113 Hz.

## 4. Calibration frame (64 bytes, type `0x0404`)

Handshake command (64 B):

```
55 AA 40 04 | 00 × 58 | 0A 0D
```

Device response:

| Offset | Content |
| --- | --- |
| 0–5 | `AA 55 40 00 04 04` |
| 6–37 | 8 × IEEE-754 float32 LE |
| 38–61 | 0 (unused by the current firmware) |
| 62–63 | `0A 0D` |

The 8 floats are, in order: voltage slope, voltage offset, gear 1 slope, gear 1 offset, gear 2 slope, gear 2 offset, gear 3 slope, gear 3 offset.

Measured values on this machine:

```
v:  6.105006468715146e-05 , 0.0
g1: 0.0012092860415577888, 0.0
g2: 0.12094057351350784 , 0.0
g3: 12.214998245239258  , 0.0
```

## 5. Conversion

```
V        = raw_v * c[0] * 100 + c[1]                    # full scale ≈ 25 V (12 bit)
gear     = raw_i >> 14          (0..3, 0 is an invalid gear)
code     = raw_i & 0x0FFF
I_µA     = code * c[2*gear] * 100 + c[2*gear+1]         # gear ≥ 1
I_A      = I_µA / 1e6
P_W      = V * I_A
```

Full-scale range for each gear (this machine): G1 ≈ 0.495 mA, G2 ≈ 49.5 mA, G3 ≈ 5.00 A — consistent with the CC's 0–5 A / µA-level measurement specification.
Gears switch automatically, and each point in a reading carries its own gear, so **different gears can be mixed within the same frame**.

> The `- V` correction term found in community documentation is not used on this machine: all offsets on this machine are 0, and the measured no-load floor is ≈ 0.12 µA / 6 mV;
> adding that term would instead introduce a false current of ~5 µA. If a machine with nonzero offsets is encountered in the future, compensation according to `c[2*gear+1]` is required before reassessment.

## 6. Other frame types (unused, for extension)

Host command types reported by community static analysis: `0x03` version, `0x04` handshake, `0x05` update, `0x06` settings (empty-payload ACK),
`0x07` test (suspected to enter DFU; PID changes to `0x7302`), `0x08` PPS status, `0xF0` on-screen resource-monitor data.
This repository implements only `0x04`; `0xF0` (pushes CPU/GPU usage to the device screen) has been verified in `IoT-Power-Tools`:
`55 AA 40 F0 + cpu + ram + gpu + year(lo,hi) + mon + day + hour + min + 0×49 + 0A 0D` (64 B).

## 7. References and differences

- `github.com/chenxuuu/IoT-Power-Tools` (GPL-3.0): source of the `0xF0` on-screen display frame format.
- `gitee.com/NOP404_admin/iot-power` (a fork after the official repository was suspended): dynamic-library API semantics (0x01/0x04/0x06/0xFF; 800 groups per CC packet).
- `github.com/y5000/IoT-Power-CC-SDK`: a secondhand description of the 3212 B frame layout, consistent with measurements on this machine (its calibration offsets are nonzero; this machine's are 0).
- Differences not adopted by this repository: serial baud rate (the Classic version is variously described as 921600 or 115200; irrelevant to the CC); the `- V` term in the calibration formula.
