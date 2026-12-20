"""USB transport for the IoT Power CC (WinUSB bulk endpoints, libusb backend).

Windows specifics that cost us an hour on 2026-12-06:
winusb.sys gives the interface out **exclusively**.  Any leftover copy of the vendor's
resource monitor (``iot-power-cc-monitor.exe``) that is still running makes every other
open fail with ``Access denied`` -- including elevated ones.  We therefore translate
errno 13 into :class:`DeviceBusy` and actively look for the usual suspects.
"""

from __future__ import annotations

import subprocess
import sys
import time

import libusb_package
import usb.core
import usb.util

from ..core.calibration import Calibration
from ..core.frames import FrameParser, StatusFrame, UnknownFrame, build_command, handshake_frame
from ..shared import constants as C


class DeviceError(RuntimeError):
    """Base class for transport problems."""


class DeviceNotFound(DeviceError):
    pass


class DeviceBusy(DeviceError):
    """The interface is claimed by another process (or the driver is mid-install)."""

    def __init__(self, message: str, holders: list[str] | None = None) -> None:
        self.holders = holders or []
        if self.holders:
            message += "\n占用嫌疑进程: " + ", ".join(self.holders)
        message += (
            "\n处理办法: 关闭 IoT Power 官方客户端 / iot-power-cc-monitor 等已打开的"
            "功耗表程序后重试；若仍失败，拔插一次设备。"
        )
        super().__init__(message)


_SUSPECT_KEYWORDS = ("iotpower", "iot-power", "iot_power", "cc-monitor", "luatpower", "monitor.exe")


def diagnose_holders() -> list[str]:
    """Best-effort list of running processes that typically hold the device."""
    try:
        if sys.platform == "win32":
            out = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=5,
            ).stdout
            names = [line.split(",")[0].strip('"') for line in out.splitlines() if line]
        else:
            out = subprocess.run(["ps", "-eo", "comm"], capture_output=True, text=True, timeout=5).stdout
            names = out.split()
    except Exception:  # noqa: BLE001 - diagnostics must never mask the real error
        return []
    own = "python" if sys.platform != "win32" else "python.exe"
    return sorted({
        n for n in names
        if n.lower() != own and any(k in n.lower() for k in _SUSPECT_KEYWORDS)
    })


def list_devices() -> list[dict[str, object]]:
    """Enumerate connected IoT Power devices."""
    backend = libusb_package.get_libusb1_backend()
    devices = []
    for dev in usb.core.find(find_all=True, idVendor=C.VID, idProduct=C.PID, backend=backend):
        try:
            product = dev.product
        except Exception:  # noqa: BLE001
            product = None
        devices.append({"vendor": dev.idVendor, "product": dev.idProduct,
                        "bus": dev.bus, "address": dev.address, "name": product})
    return devices


class UsbTransport:
    """Blocking reader over bulk IN ``0x81`` with handshake support."""

    def __init__(self, vid: int = C.VID, pid: int = C.PID) -> None:
        self.vid, self.pid = vid, pid
        self._dev: usb.core.Device | None = None
        self._ctx = None
        self._claimed = False
        self._closed = False
        self.last_recovery: str | None = None
        self._name = f"{vid:04x}:{pid:04x}"

    # ------------------------------------------------------------------ open
    def __enter__(self) -> "UsbTransport":
        self.open()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def open(self, retry_for_s: float = 2.5) -> None:
        """Open + claim the interface, retrying briefly.

        The interface is occasionally refused right after the previous owner closed it
        (USB layer still tearing the pipe down), so a short retry avoids false "busy".
        """
        deadline = time.time() + retry_for_s
        while True:
            try:
                self._open_once()
                return
            except DeviceBusy:
                if time.time() >= deadline:
                    raise
                time.sleep(0.3)

    def _open_once(self) -> None:
        backend = libusb_package.get_libusb1_backend()
        dev = usb.core.find(idVendor=self.vid, idProduct=self.pid, backend=backend)
        if dev is None:
            raise DeviceNotFound(
                f"未找到 {self.vid:04x}:{self.pid:04x}。请确认用数据线接到设备的 PC 口"
                "（不是输出口），并换一个直连主板的 USB 口重试。"
            )
        ctx = dev._ctx
        try:
            ctx.managed_open()
        except usb.core.USBError as exc:
            if exc.errno == 13:
                raise DeviceBusy("设备被其它程序独占（WinUSB Access denied）", diagnose_holders()) from exc
            raise DeviceError(f"打开设备失败: {exc}") from exc
        try:
            dev.set_configuration()
        except usb.core.USBError:
            pass  # already configured by the driver
        try:
            ctx.managed_claim_interface(dev, C.INTERFACE)
        except usb.core.USBError as exc:
            ctx.managed_close()
            if exc.errno == 13:
                raise DeviceBusy("接口已被其它程序占用（WinUSB Access denied）", diagnose_holders()) from exc
            raise DeviceError(f"声明接口失败: {exc}") from exc
        self._dev, self._ctx, self._claimed = dev, ctx, True
        try:
            name = dev.product
            if name:
                self._name = name.strip("\x00")
        except Exception:  # noqa: BLE001
            pass
        # 刚打开时 IN 管道里可能积压着设备一直在推的采样帧，也会残留 halt 状态。
        # 先清 halt + 丢弃积压，握手才能及时收到应答（否则会误报"没收到标定帧"）。
        self._drain()

    def _drain(self, budget_s: float = 0.25) -> None:
        for ep in (C.EP_IN, C.EP_OUT):
            try:
                self._dev.clear_halt(ep)  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                pass
        deadline = time.time() + budget_s
        while time.time() < deadline:
            try:
                if not self._dev.read(C.EP_IN, 65536, timeout=50):  # type: ignore[union-attr]
                    continue
            except usb.core.USBTimeoutError:
                return
            except usb.core.USBError:
                return

    # ------------------------------------------------------------- handshake
    def handshake(self, timeout_s: float = C.HANDSHAKE_TIMEOUT_S,
                  retry: int = 3) -> Calibration:
        """Send the init command and return the calibration the device reports.

        Retries the command a few times: right after a reconnect the device may still be
        flushing its sample backlog and miss the first request (seen in real start/stop
        cycles).
        """
        if self._dev is None:
            raise DeviceError("设备尚未打开")
        parser = FrameParser()
        deadline = time.time() + timeout_s
        for attempt in range(retry):
            try:
                self._dev.write(C.EP_OUT, handshake_frame(), timeout=1000)
            except usb.core.USBError as exc:
                if attempt == retry - 1:
                    raise DeviceError(f"发送握手命令失败: {exc}") from exc
            while time.time() < deadline:
                for frame in parser.feed(self.read(timeout_ms=200)):
                    if isinstance(frame, StatusFrame):
                        return Calibration.from_coefficients(frame.coefficients)
                if time.time() - (deadline - timeout_s) > (attempt + 1) * timeout_s / retry:
                    break
        raise DeviceError(
            f"{timeout_s:.1f}s 内没有收到标定帧（kind 0x0404，已重试 {retry} 次）。"
            "设备可能固件版本不同，或仍被其它程序占用；拔插一次再试。"
        )

    # ------------------------------------------------------------------ read
    def read_version(self, timeout_s: float = 1.5) -> str:
        """Ask the firmware version (cmd 0x03 -> reply kind 0x0403, ASCII)."""
        if self._dev is None:
            raise DeviceError("设备尚未打开")
        self._dev.write(C.EP_OUT, build_command(C.CMD_VERSION), timeout=1000)
        parser = FrameParser()
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            for frame in parser.feed(self.read(timeout_ms=200)):
                if isinstance(frame, UnknownFrame) and frame.kind == 0x0403:
                    text = frame.raw[6:].split(b"\x00", 1)[0]
                    return text.decode("ascii", "replace").strip()
        raise DeviceError("没有收到版本应答")

    def read(self, max_bytes: int = 65536, timeout_ms: int = C.READ_TIMEOUT_MS) -> bytes:
        if self._dev is None:
            raise DeviceError("设备尚未打开")
        try:
            return bytes(self._dev.read(C.EP_IN, max_bytes, timeout=timeout_ms))
        except usb.core.USBTimeoutError:
            return b""
        except usb.core.USBError as exc:
            if exc.errno == 13:
                raise DeviceBusy("读取过程中设备被抢占（WinUSB Access denied）", diagnose_holders()) from exc
            if exc.errno in (32, 60, 10060) or "pipe" in str(exc).lower():
                # endpoint stalled (typical after the previous owner was killed mid-stream)
                self._recover("读端点 stall")
                return b""
            raise DeviceError(f"读取失败: {exc}") from exc

    def _recover(self, reason: str) -> None:
        """Clear halted pipes once; surfaces the reason in the error/status text."""
        self.last_recovery = reason
        for ep in (C.EP_IN, C.EP_OUT):
            try:
                self._dev.clear_halt(ep)  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001 - recovery is best effort
                pass
        time.sleep(0.05)

    # ----------------------------------------------------------------- close
    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        dev, ctx = self._dev, self._ctx
        try:
            if dev is not None and self._claimed:
                usb.util.release_interface(dev, C.INTERFACE)
        except Exception:  # noqa: BLE001
            pass
        try:
            if dev is not None:
                usb.util.dispose_resources(dev)
            if ctx is not None:
                ctx.managed_close()
        except Exception:  # noqa: BLE001
            pass
        self._dev, self._ctx, self._claimed = None, None, False

    @property
    def name(self) -> str:
        return self._name
