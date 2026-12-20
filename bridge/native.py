"""Thin C ABI. No shadow state machine or second implementation of the face."""
import ctypes as c
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEECH = ROOT / "build/robot-speech.exe"


class Native:
    def __init__(self, timeouts=(12, 30, 120), clock=time.monotonic):
        self.clock = clock
        self.start = clock()
        self.dll = d = c.CDLL(str(ROOT / "build/robot-desktop.dll"))
        d.robot_create.argtypes = [c.c_uint32] * 3
        d.robot_create.restype = c.c_void_p
        d.robot_close.argtypes = [c.c_void_p]
        d.robot_close.restype = None
        d.robot_command.argtypes = [c.c_void_p, c.c_char_p, c.c_uint32]
        d.robot_command.restype = c.c_char_p
        d.robot_frame.argtypes = [c.c_void_p, c.c_void_p, c.c_uint32]
        d.robot_frame.restype = None
        if len(timeouts) != 3 or any(not 1 <= s <= 300 for s in timeouts):
            raise ValueError("三个超时均需在 1 至 300 秒之间。")
        self.ctx = d.robot_create(*(int(s * 1000) for s in timeouts))
        if not self.ctx:
            raise MemoryError()
        self.buffer = c.create_string_buffer(320 * 240 * 3)

    def close(self):
        if self.ctx:
            self.dll.robot_close(self.ctx)
            self.ctx = None

    def now(self):
        if not self.ctx:
            raise RuntimeError("模拟器已断开。")
        return round((self.clock() - self.start) * 1000)

    def command(self, line):
        if not line.isascii() or not line.isprintable() or not 0 < len(line) <= 63:
            raise ValueError("无效的设备指令")
        out = self.dll.robot_command(self.ctx, line.encode(), self.now()).decode().splitlines()
        if not out or out[0].startswith("error"):
            raise ValueError(f"设备拒绝指令 {line}")
        if line in ("info", "pose"):
            return dict(part.split("=", 1) for part in out[0].split())
        return out[0] == "ok"

    def frame(self):
        self.dll.robot_frame(self.ctx, self.buffer, self.now())
        return b"P6\n320 240\n255\n" + self.buffer.raw
