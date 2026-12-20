"""Windows SAPI checks. All synthesis goes to disposable files, never speakers."""

import array
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import wave


SPEECH = Path(os.environ.get("NIVEA_TEST_SPEECH", Path(__file__).resolve().parents[1]
                             / "build" / "robot-speech.exe"))


@unittest.skipUnless(sys.platform == "win32", "Windows SAPI only")
class SpeechOptions(unittest.TestCase):
    def run_helper(self, *args, data=b"", code=0):
        result = subprocess.run([SPEECH, *args], input=data, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr.decode("utf-8"))
        self.assertNotIn(b"playing", result.stdout)
        return result.stdout.decode("utf-8").splitlines()

    def voices(self):
        result = subprocess.run([SPEECH, "--voices"], input=b"", capture_output=True, timeout=10)
        if result.returncode == 3:
            self.skipTest("No Chinese SAPI voice installed")
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8"))
        names = result.stdout.decode("utf-8").splitlines()
        self.assertTrue(names and all(names))
        self.assertEqual(len(names), len(set(names)))
        return names

    def test_names_can_be_selected(self):
        names = self.voices()
        self.assertIn("selected=" + names[0], self.run_helper("--check"))
        for name in names:
            out = self.run_helper("--voice-name", name, "--check")
            self.assertIn("selected=" + name, out)

    def test_invalid_parameters(self):
        for options in (("--volume", "-1"), ("--volume", "101"), ("--rate", "11"),
                        ("--rate", "-11"), ("--rate", "2.2"), ("--rate", "1", "--rate", "2"),
                        ("--voice-name", ""), ("--rate", ""), ("--volume", "100x"),
                        ("--rate", "9" * 50), ("--voice-name",), ("--voices", "--check")):
            with self.subTest(options=options):
                self.run_helper("--check", *options, code=2)

    def test_invalid_voice_redirect_and_input(self):
        with TemporaryDirectory() as folder:
            out = Path(folder).resolve() / "语音.wav"
            args = ("--notify", "--wav", out)
            self.run_helper(*args, "--voice-name", "__missing_voice__", data=b"test", code=3)
            self.run_helper(*args, data=b"\xff", code=2)
            self.assertFalse(out.exists())

    def test_pcm_rate_volume_and_silent_notify(self):
        name = self.voices()[0]
        with TemporaryDirectory() as folder:
            def capture(rate, volume):
                out = Path(folder).resolve() / f"语音-{rate}-{volume}.wav"
                args = ("--voice-name", name, "--volume", str(volume), "--wav", out,
                        "--rate", str(rate), "--notify")
                self.assertFalse(self.run_helper(*args, data="你好，我是小方块。".encode()))
                with wave.open(str(out), "rb") as wav:
                    self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()),
                                     (22050, 1, 2))
                    return array.array("h", wav.readframes(wav.getnframes()))

            slow = capture(-10, 100)
            fast = capture(10, 100)
            self.assertGreater(len(slow), len(fast))
            self.assertTrue(any(fast))
            self.assertFalse(any(capture(0, 0)))
            self.assertLess(max(map(abs, capture(0, 35))), max(map(abs, capture(0, 100))))


if __name__ == "__main__":
    unittest.main()
