"""One request at a time over the Nivea simulator's line protocol."""

from contextlib import suppress
from queue import Empty, Queue
import subprocess
from threading import Thread


def bounded(task, seconds):
    """Limit wall time even for blocking Windows pipe I/O or DNS lookup."""
    result = Queue(maxsize=1)

    def run():
        try:
            result.put((task(), None))
        except Exception as error:
            result.put((None, error))

    Thread(target=run, daemon=True).start()
    try:
        value, error = result.get(timeout=seconds)
    except Empty:
        raise TimeoutError("等待响应超时") from None
    if error:
        raise error
    return value


class LinkError(Exception):
    """Never retry a command on a disconnected or out-of-sync stream."""


class Simulator:
    def __init__(self, argv, timeout=3, trace=False):
        self.argv, self.timeout, self.trace = argv, timeout, trace
        self.process = None

    def __enter__(self):
        self.process = subprocess.Popen(self.argv, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, bufsize=0)
        self.command(None)  # Startup state.
        return self

    def _line(self):
        line = self.process.stdout.readline(512)
        if not line.endswith(b"\n"):
            raise LinkError("模拟器已断开或返回了不完整的响应。")
        return line.decode("ascii").rstrip("\r\n")

    def _exchange(self, command):
        if command is not None:
            data = (command + "\n").encode("ascii")
            if self.process.stdin.write(data) != len(data):
                raise LinkError("模拟器写入不完整。")
        if command == "quit":
            return "", ""
        status = "ok"
        if command and command not in ("info", "pose", "hardware") and not command.startswith("advance "):
            status = self._line()
            if status.startswith("error"):
                return status, ""
            if status != "ok" and not status.startswith("ignored "):
                raise LinkError("模拟器协议版本不匹配。")
        state = self._line()
        if state.startswith("error"):
            return state, ""
        prefix = {"pose": "gaze_x=", "hardware": "device="}.get(command, "state=")
        if not state.startswith(prefix):
            raise LinkError("模拟器状态响应无效。")
        return status, state

    def command(self, command):
        if not self.process:
            raise LinkError("模拟器未连接。")
        try:
            status, state = bounded(lambda: self._exchange(command), self.timeout)
        except (OSError, UnicodeError) as exc:
            self._stop()
            raise LinkError("模拟器通信超时或连接中断。") from exc
        except BaseException:
            self._stop()
            raise
        if self.trace:
            print(f"  {command or 'start'} → {status} {state}")
        if status != "ok":
            raise ValueError(f"设备拒绝了指令 {command}（{status}）")
        return state

    def _stop(self):
        process, self.process = self.process, None
        if process:
            if process.poll() is None:
                with suppress(OSError, subprocess.TimeoutExpired):
                    process.kill()
                    process.wait(timeout=1)
            process.stdin.close()
            process.stdout.close()

    def __exit__(self, *_):
        try:
            if self.process:
                with suppress(OSError, subprocess.TimeoutExpired, LinkError):
                    bounded(lambda: self._exchange("quit"), self.timeout)
                    self.process.wait(timeout=1)
        finally:
            self._stop()
