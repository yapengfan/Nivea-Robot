"""In-memory serial fixtures only. Never enumerate or open host ports."""

from collections import deque
from itertools import count
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from channel import LinkError
from serial_link import SerialLink


INFO = b"state=awake muted=0 session=0 remaining_ms=45000 fault=none\r\n"
FACE = b"state=awake face=(o_o)\r\n"
POSE = b"gaze_x=-20 gaze_y=10 openness=100 motion=track activity=idle vision=0\n"


class FakeSerial:
    def __init__(self):
        self.commands = []
        self.script = deque()
        self.pending = deque()
        self.is_open = False
        self.rts = self.dtr = True

    def open(self):
        self.opened_as = (self.port, self.dtr, self.rts)
        self.is_open = True

    def reset_input_buffer(self):
        self.pending.clear()

    def close(self):
        self.is_open = False

    def write(self, data):
        self.commands.append(data)
        self.pending.extend(self.script.popleft())
        return len(data)

    def read_until(self, expected, size):
        return self.pending.popleft() if self.pending else b""


class SerialTests(unittest.TestCase):
    def setUp(self):
        self.serial = FakeSerial()
        self.factory = Mock(return_value=self.serial)
        modules = patch.dict(sys.modules, {"serial": SimpleNamespace(Serial=self.factory)})
        clock = patch("serial_link.monotonic", side_effect=count(step=0.05))
        for hook in (modules, clock):
            hook.start()
            self.addCleanup(hook.stop)

    def test_optional_dependency_and_explicit_local_port(self):
        for bad in ("COM0", "COM01", "COM1000", "COM4\n", "socket://host:123", "/dev/ttyS0"):
            with self.subTest(port=bad), self.assertRaises(ValueError):
                SerialLink(bad)
        self.factory.assert_not_called()
        with patch.dict(sys.modules, {"serial": None}), self.assertRaisesRegex(LinkError, "pyserial"):
            with SerialLink("COM1"):
                self.fail("unexpected open")

    def test_framing_and_async_notifications(self):
        self.serial.script.extend([
            [b"ESP32-S3 boot \xff\r\n", FACE, INFO[:13], b"", INFO[13:]],
            [FACE, b"x" * 256, b"ok\n", b"ok\r\n", b"state=listening face=(o_o)?\n"],
            [FACE, b"state=listening muted=0 session=9 remaining_ms=11000 fault=none\n"],
            [FACE, POSE],
            [FACE, b"device=cores3 detected=1 lcd=320x240 buffer=1\r\n"],
        ])
        with SerialLink("com999") as link:
            self.assertEqual(self.serial.opened_as, ("COM999", False, False))
            self.factory.assert_called_once_with(port=None, baudrate=115200, timeout=0.1,
                                                 write_timeout=0.5)
            self.assertEqual(link.command("listen"), "state=listening face=(o_o)?")
            self.assertIn("session=9 ", link.command("info"))
            self.assertEqual(link.command("pose"), POSE.decode().strip())
            self.assertIn("lcd=320x240", link.command("hardware"))
            for command in ("advance 1", "quit", "wake\nsleep", "touch\r"):
                with self.assertRaises(ValueError):
                    link.command(command)
        self.assertFalse(self.serial.is_open)
        self.assertEqual(self.serial.commands, [b"info\n", b"listen\n", b"info\n", b"pose\n", b"hardware\n"])

    def test_rejection_consumes_its_face_without_disconnect(self):
        self.serial.script.extend([[INFO], [b"ignored stale-session\n", FACE],
                                   [b"error invalid-argument\n"], [INFO]])
        with SerialLink("COM7") as link:
            with self.assertRaisesRegex(ValueError, "stale-session"):
                link.command("speak 7")
            self.assertFalse(self.serial.pending)
            with self.assertRaisesRegex(ValueError, "invalid-argument"):
                link.command("hour 25")
            self.assertEqual(link.command("info"), INFO.decode().strip())

    def test_only_probe_retries_timeout_disconnects(self):
        self.serial.script.extend([[], [INFO], [FACE, b"ok\n"]])
        with SerialLink("COM1") as link:
            with self.assertRaisesRegex(LinkError, "超时"):
                link.command("listen")
            self.assertFalse(self.serial.is_open)
            with self.assertRaises(LinkError):
                link.command("info")
        self.assertEqual(self.serial.commands, [b"info\n", b"info\n", b"listen\n"])

    def test_bad_handshake_closes_port(self):
        self.serial.script.append([b"error unknown-command\n"])
        with self.assertRaises(LinkError):
            with SerialLink("COM2"):
                self.fail("unexpected handshake")
        self.assertFalse(self.serial.is_open)

    def test_failed_write_closes_port(self):
        self.serial.script.append([INFO])
        with SerialLink("COM3") as link:
            self.serial.write = Mock(side_effect=OSError("disconnected"))
            with self.assertRaises(LinkError):
                link.command("touch")
            self.serial.write.assert_called_once_with(b"touch\n")
            self.assertFalse(self.serial.is_open)


if __name__ == "__main__":
    unittest.main()
