"""Optional local Windows serial transport for the Nivea firmware."""

from contextlib import suppress
import re
from time import monotonic

from channel import LinkError


INFO = re.compile(r"state=[a-z]+ muted=[01] session=\d+ remaining_ms=\d+ fault=[a-z-]+")
POSE = re.compile(r"gaze_x=-?\d+ gaze_y=-?\d+ [ -~]+")
HARDWARE = re.compile(r"device=[ -~]+")
FACE = re.compile(r"state=[a-z]+ face=[ -~]+")


class SerialLink:
    def __init__(self, port, trace=False):
        if not re.fullmatch(r"COM[1-9][0-9]{0,2}", port, re.ASCII | re.IGNORECASE):
            raise ValueError("请指定本机串口 COM1 至 COM999。")
        self.port = port.upper()
        self.trace = trace
        self.device = None

    def __enter__(self):
        try:
            from serial import Serial
        except ImportError:
            raise LinkError("串口模式需要可选依赖 pyserial。") from None
        try:
            # Configure inactive control lines before opening. Some USB adapters
            # still reset the MCU on open, so the first info probe can be lost.
            self.device = Serial(port=None, baudrate=115200, timeout=0.1, write_timeout=0.5)
            self.device.dtr = False
            self.device.rts = False
            self.device.port = self.port
            self.device.open()
            self.device.reset_input_buffer()
            self._exchange("info", handshake=True)
        except OSError as error:
            self._close()
            raise LinkError(f"无法打开 {self.port} 或完成固件握手。") from error
        except BaseException:
            self._close()
            raise
        return self

    def _close(self):
        device, self.device = self.device, None
        if device is not None:
            with suppress(OSError):
                device.close()

    def __exit__(self, *_):
        self._close()

    def _exchange(self, command, handshake=False):
        data = (command + "\n").encode("ascii")
        response = {"info": INFO, "pose": POSE, "hardware": HARDWARE}.get(command)
        status = "ok" if response else None
        start = monotonic()
        next_write = start
        partial = b""
        while (now := monotonic()) - start < 3:
            if now >= next_write:
                # Only the read-only startup probe may be repeated.
                if self.device.write(data) != len(data):
                    raise LinkError("串口写入不完整。")
                next_write = now + 1 if handshake else float("inf")
            chunk = self.device.read_until(b"\n", size=256)
            # A read timeout can split a frame. Discard oversized boot logs
            # through their newline without interpreting any suffix as an ACK.
            if partial is not None:
                partial = partial + chunk if len(partial) + len(chunk) <= 256 else None
            if not chunk.endswith(b"\n"):
                continue
            line = (partial or b"").decode("ascii", errors="replace").rstrip("\r\n")
            partial = b""
            if re.fullmatch(r"error [a-z-]+", line):
                if handshake:
                    raise LinkError("设备不支持 info，请核对 Nivea 固件版本。")
                return line, ""
            if status is None:
                # Asynchronous face notifications can precede the actual ACK.
                if re.fullmatch(r"ok|ignored [a-z-]+", line):
                    status = line
            elif (response or FACE).fullmatch(line):
                return status, line
        raise LinkError(f"{self.port} 等待 {command} 超时，串口已断开。")

    def command(self, command):
        if self.device is None:
            raise LinkError("串口未连接。")
        if not re.fullmatch(r"[!-~][ -~]{0,62}", command):
            raise ValueError("串口仅接受单行 ASCII 指令。")
        if command.split()[0] in ("advance", "quit", "help", "status"):
            raise ValueError("串口使用实时时钟，请用 /info 或 /pose 查询。")
        try:
            status, state = self._exchange(command)
        except OSError as error:
            self._close()
            raise LinkError(f"{self.port} 通信失败。") from error
        except BaseException:
            self._close()
            raise
        if self.trace:
            print(f"  {command} → {status} {state}")
        if status != "ok":
            raise ValueError(f"设备拒绝了指令 {command}（{status}）")
        return state
