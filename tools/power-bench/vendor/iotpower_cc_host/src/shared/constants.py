"""Protocol constants for the AirM2M / 合宙 IoT Power CC power analyser.

Verified on real hardware (2026-12-06, unit CC-7A5DC6A10):
  * USB  : VID:PID 1209:7301, vendor-specific interface 0, bulk IN 0x81 / OUT 0x02, 64 B packets
  * frames are little-endian, framed as ``AA 55 <len u16> <kind u16> ... 0A 0D``
  * host -> device commands use the mirrored header ``55 AA 40 <kind> ... 0A 0D``

Keep this module dependency-free (standard library only): it is the bottom layer.
"""

from __future__ import annotations

# ---------------------------------------------------------------- transport
VID = 0x1209
PID = 0x7301
USB_VENDOR_STRING = "1209:7301"
EP_IN = 0x81
EP_OUT = 0x02
USB_PACKET_SIZE = 64
INTERFACE = 0

# ---------------------------------------------------------------- framing
DEVICE_HEADER = b"\xaa\x55"  # device -> host
HOST_HEADER = b"\x55\xaa"  # host -> device
FRAME_TAIL = b"\x0a\x0d"

STATUS_FRAME_LEN = 64
SAMPLE_FRAME_LEN = 3212
SAMPLE_COUNT = 800  # samples per sample frame
SAMPLE_PAIR_LEN = 4  # voltage u16 + current u16

KIND_STATUS = 0x0404  # reply to the handshake, carries calibration
KIND_SAMPLE = 0x0401  # 800 current/voltage pairs
KIND_SET_ACK = 0x0600  # ack of an output setting (kind 0x06)

# host command kinds (byte 3 of a 55 AA 40 <kind> frame)
CMD_VERSION = 0x03
CMD_HANDSHAKE = 0x04
CMD_SET = 0x05
CMD_TEST = 0x07
CMD_PPS_STATUS = 0x08
CMD_MONITOR = 0xF0  # the "resource monitor" frame used by the vendor tool

# ---------------------------------------------------------------- sampling
SAMPLE_RATE_HZ = 10_000  # device reports 800 samples per 10 Hz frame
FRAMES_PER_SECOND = SAMPLE_RATE_HZ / SAMPLE_COUNT
HANDSHAKE_TIMEOUT_S = 2.0
READ_TIMEOUT_MS = 500

# current gear is encoded in the two high bits of the raw current word
GEAR_SHIFT = 14
GEAR_MASK = 0x03
CODE_MASK = 0x0FFF
