"""Exercise the built Windows programs silently. No audio device or network needed."""

from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
from bridge import handle, turn
from channel import Simulator
from dialogue import Memory
from playback import SPEECH, narrate


@unittest.skipUnless(sys.platform == "win32", "Windows builds only")
class WindowsTests(unittest.TestCase):
    def test_live_preview_protocol(self):
        preview = ROOT / "build" / "robot-preview.exe"
        start = subprocess.STARTUPINFO()
        start.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        start.wShowWindow = subprocess.SW_HIDE
        launch = subprocess.Popen

        def hidden(*args, **kwargs):
            return launch(*args, startupinfo=start, **kwargs)

        output = StringIO()
        with patch("channel.subprocess.Popen", side_effect=hidden), closing(Memory()) as memory, \
                redirect_stdout(output), Simulator([str(preview), "--bridge"]) as robot:
            process = robot.process
            self.assertIn("state=awake", robot.command("info"))
            handle("/activity work", robot, memory, None, realtime=True)
            handle("/progress 38", robot, memory, None, realtime=True)
            handle("/progress 100", robot, memory, None, realtime=True)
            self.assertIn("state=happy", robot.command("info"))
            robot.command("listen")  # Simulate the user starting via touch.
            turn(robot, memory, None, "你好", realtime=True)
            self.assertIn("state=awake", robot.command("info"))
            self.assertIn("activity=work", robot.command("pose"))
            with self.assertRaises(ValueError):
                handle("/advance 1", robot, memory, None, realtime=True)
            robot.command("mute")
            with self.assertRaises(ValueError):
                turn(robot, memory, None, "不会发出", realtime=True)
            self.assertEqual(len(memory.recent()), 1)
        self.assertEqual(process.returncode, 0)
        self.assertIn("你好", output.getvalue())

    def test_silent_speech_file(self):
        check = subprocess.run([SPEECH, "--check"], capture_output=True, timeout=10)
        if check.returncode == 3:
            self.skipTest("No Chinese SAPI voice installed")
        self.assertEqual(check.returncode, 0, check.stderr)
        with TemporaryDirectory() as folder:
            target = Path(folder).resolve() / "test.wav"

            def write():
                return subprocess.run([SPEECH, "--wav", target], input="你好，小方块".encode(),
                                      capture_output=True, timeout=15)

            result = write()
            self.assertEqual(result.returncode, 0, result.stderr)
            initial = target.read_bytes()
            with wave.open(str(target), "rb") as wav:
                self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()),
                                 (22050, 1, 2))
                self.assertGreater(wav.getnframes(), 2205)
                self.assertTrue(any(wav.readframes(wav.getnframes())))
            self.assertEqual(write().returncode, 5)
            self.assertEqual(initial, target.read_bytes())

    @patch("playback.subprocess.Popen")
    def test_cancel_stops_playback(self, launch):
        player = launch.return_value
        player.communicate.side_effect = [subprocess.TimeoutExpired("speech", 0.15), (None, b"")]
        player.poll.return_value = None
        robot = Mock()
        robot.command.return_value = "state=speaking muted=0 session=2"
        with self.assertRaisesRegex(ValueError, "已停止"):
            narrate(robot, "1", "你好")
        player.kill.assert_called_once()


if __name__ == "__main__":
    unittest.main()
