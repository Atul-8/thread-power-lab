"""Streaming frame parser for the IoT Power CC wire format.

The device pushes a contiguous byte stream over bulk IN; USB transfer boundaries are
NOT frame boundaries.  A single transfer may start in the middle of a frame, contain
one and a half frames, or contain a status frame immediately followed by sample frames,
so the parser has to resynchronise on the header and honour the little-endian length.

Wire format (verified on hardware)::

    AA 55 <len u16 LE> <kind u16 LE> <payload ...> 0A 0D
    len  = total frame length including header and tail
    kind = 04 04 -> status / calibration reply (64 B)
           01 04 -> 800 x (voltage u16 LE, current u16 LE) + packet id u32 LE (3212 B)
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

from ..shared import constants as C


class FrameError(ValueError):
    """Raised when a frame passes the length check but its body is inconsistent."""


@dataclass(frozen=True, slots=True)
class SampleFrame:
    """One 3212-byte sample frame: 800 (voltage_raw, current_raw) pairs plus packet id."""

    samples: np.ndarray  # shape (800, 2), dtype uint16
    packet_id: int

    @property
    def voltage_raw(self) -> np.ndarray:
        return self.samples[:, 0]

    @property
    def current_raw(self) -> np.ndarray:
        return self.samples[:, 1]


@dataclass(frozen=True, slots=True)
class StatusFrame:
    """Calibration reply: 8 little-endian float32 values."""

    coefficients: tuple[float, ...]
    raw: bytes


@dataclass(frozen=True, slots=True)
class UnknownFrame:
    length: int
    kind: int
    raw: bytes


Frame = SampleFrame | StatusFrame | UnknownFrame


class FrameParser:
    """Incremental parser: ``feed()`` chunks, get complete frames back."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.dropped_bytes = 0  # bytes discarded while hunting for a header

    # ---------------------------------------------------------------- public
    def feed(self, chunk: bytes) -> list[Frame]:
        self._buf += chunk
        frames: list[Frame] = []
        while True:
            frame = self._next_frame()
            if frame is None:
                return frames
            frames.append(frame)

    def reset(self) -> None:
        self._buf.clear()

    @property
    def pending_bytes(self) -> int:
        return len(self._buf)

    # --------------------------------------------------------------- private
    def _drop(self, count: int) -> None:
        del self._buf[:count]
        self.dropped_bytes += count

    def _next_frame(self) -> Frame | None:
        buf = self._buf
        while True:
            idx = buf.find(C.DEVICE_HEADER)
            if idx < 0:
                # keep the last byte: it may be the first half of a split header
                keep = 1 if buf[-1:] == C.DEVICE_HEADER[:1] else 0
                if len(buf) - keep:
                    self._drop(len(buf) - keep)
                return None
            if idx > 0:
                self._drop(idx)
            if len(buf) < 4:
                return None

            length = buf[2] | (buf[3] << 8)
            if not C.STATUS_FRAME_LEN <= length <= C.SAMPLE_FRAME_LEN:
                # bogus length: not a frame boundary, skip the header byte
                self._drop(2)
                continue
            if len(buf) < length:
                return None
            if bytes(buf[length - 2:length]) != C.FRAME_TAIL:
                self._drop(2)
                continue

            raw = bytes(buf[:length])
            del buf[:length]
            return self._decode(raw)

    @staticmethod
    def _decode(raw: bytes) -> Frame:
        kind = raw[4] | (raw[5] << 8)
        if len(raw) == C.STATUS_FRAME_LEN and kind == C.KIND_STATUS:
            coefficients = struct.unpack("<8f", raw[6:38])
            return StatusFrame(coefficients=coefficients, raw=raw)
        if len(raw) == C.SAMPLE_FRAME_LEN and kind == C.KIND_SAMPLE:
            samples = np.frombuffer(raw, dtype="<u2", count=C.SAMPLE_COUNT * 2, offset=6)
            samples = samples.reshape(C.SAMPLE_COUNT, 2).copy()
            packet_id = struct.unpack("<I", raw[6 + C.SAMPLE_COUNT * C.SAMPLE_PAIR_LEN:
                                               6 + C.SAMPLE_COUNT * C.SAMPLE_PAIR_LEN + 4])[0]
            return SampleFrame(samples=samples, packet_id=packet_id)
        return UnknownFrame(length=len(raw), kind=kind, raw=raw)


def build_command(kind: int, payload: bytes = b"") -> bytes:
    """Build a 64-byte host command frame ``55 AA 40 <kind> <payload> 0A 0D``."""
    body = bytes([0x55, 0xAA, 0x40, kind & 0xFF]) + payload
    if len(body) > C.USB_PACKET_SIZE - 2:
        raise ValueError(f"payload too long for a 64-byte command: {len(body) + 2}")
    body += b"\x00" * (C.USB_PACKET_SIZE - 2 - len(body))
    return body + C.FRAME_TAIL


def handshake_frame() -> bytes:
    """The frame the vendor DLL's ``iot_uart_send_initial`` sends to a CC."""
    return build_command(C.CMD_HANDSHAKE)
