"""Offline voice tests. No physical input, playback or external service."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch
import wave

from hearing import (CloudHearing, Hearing, MODEL_DIR, NoSpeech, list_microphones,
                     matches_wake_word, wait_for_wake_word)


HAS_NUMPY = find_spec("numpy") is not None
SPEECH = MODEL_DIR.parents[1] / "build" / "robot-speech.exe"


class WakeTests(unittest.TestCase):
    def test_local_wake_only(self):
        local = Hearing()
        local.listen = Mock(side_effect=[NoSpeech(), "你好，今天天气怎么样？", "你好，妮维亚。"])
        self.assertTrue(wait_for_wake_word(None, Event(), Mock(), Mock(), hearing=local))
        self.assertEqual(local.listen.call_count, 3)
        self.assertTrue(matches_wake_word("你好妮薇娅"))
        self.assertFalse(matches_wake_word("他说你好妮薇娅"))
        cloud = CloudHearing("https://example.invalid/asr", "test")
        with self.assertRaisesRegex(ValueError, "本地"):
            wait_for_wake_word(None, Event(), Mock(), Mock(), hearing=cloud)

    @patch("hearing._audio")
    def test_cancel_before_start(self, audio):
        cancel = Event()
        cancel.set()
        self.assertFalse(wait_for_wake_word(None, cancel, Mock(), Mock()))
        with self.assertRaisesRegex(RuntimeError, "取消"):
            Hearing().listen(None, cancel, Event(), Mock(), Mock())
        audio.assert_not_called()

    def test_bad_endpoints(self):
        for url in ("http://example.invalid/asr", "https://user:bad@example.invalid/asr",
                    "https://example.invalid/asr?key=bad", "file:///path"):
            with self.assertRaises(ValueError):
                CloudHearing(url, "test")

    @patch("hearing._audio")
    def test_only_inputs_are_listed(self, audio):
        sd = audio.return_value
        sd.query_hostapis.return_value = [{"name": "Test"}]
        sd.query_devices.return_value = [dict(max_input_channels=0),
                                         dict(max_input_channels=2, name="麦克风", hostapi=0)]
        self.assertEqual(list_microphones(), [(None, "系统默认麦克风"), (1, "麦克风 (Test)")])
        sd.InputStream.assert_not_called()


class FakeStream:
    def __init__(self, **options):
        self.callback = options["callback"]
        self.blocks = 0
        self.loud = 10
        self.closed = False

    def start(self):
        pass

    @property
    def active(self):
        import numpy as np
        level = 0.1 if self.blocks < self.loud else 0.0
        self.blocks += 1
        self.callback(np.full((320, 1), level, dtype=np.float32), 320, None, None)
        return True

    def close(self):
        self.closed = True


@unittest.skipUnless(HAS_NUMPY, "requires numpy")
class CaptureTests(unittest.TestCase):
    def setUp(self):
        audio = patch("hearing._audio")
        sd = audio.start().return_value
        self.addCleanup(audio.stop)
        sd.query_devices.return_value = {"default_samplerate": 16000}
        sd.PortAudioError = OSError
        self.sd = sd
        self.local = Hearing()
        self.local._prepare = Mock()
        self.local._decode = Mock(return_value="文字")
        self.cancel, self.finish = Event(), Event()
        self.stages = []

    def stage(self, value):
        self.stages.append(value)
        self.assertEqual(self.stream.closed, value == "recognizing")

    def listen(self, callback, loud=10):
        def open_fake(**options):
            stream = FakeStream(**options)
            stream.loud = loud
            self.stream = stream
            return stream
        self.sd.InputStream.side_effect = open_fake
        return self.local.listen(3, self.cancel, self.finish, callback, self.stage)

    def test_endpoint_and_release(self):
        levels = []
        self.assertEqual(self.listen(levels.append), "文字")
        self.assertEqual(self.stages, ["recording", "recognizing"])
        self.assertEqual(len(levels), 45)
        self.assertTrue(all(0 <= level <= 100 for level in levels))
        self.assertEqual(self.sd.InputStream.call_args.kwargs["device"], 3)

    def test_silence_and_duration_limit(self):
        with self.assertRaises(NoSpeech):
            self.listen(Mock(), loud=0)
        self.assertTrue(self.stream.closed)
        self.assertEqual(self.stream.blocks, 400)
        self.local._decode.assert_not_called()
        self.assertEqual(self.listen(Mock(), loud=500), "文字")
        self.assertEqual(self.stream.blocks, 400)

    def test_finish_and_cancel(self):
        self.listen(lambda level: self.finish.set() if self.stream.blocks == 7 else None)
        self.assertEqual(self.stream.blocks, 7)
        self.finish.clear()
        with self.assertRaisesRegex(RuntimeError, "取消"):
            self.listen(lambda level: self.cancel.set())
        self.assertTrue(self.stream.closed)
        self.local._decode.assert_called_once()

    def test_cancel_during_decode_discards_text(self):
        def delayed(*_):
            self.cancel.set()
            return "旧结果"
        self.local._decode.side_effect = delayed
        with self.assertRaisesRegex(RuntimeError, "取消"):
            self.listen(Mock())


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.received.append((self.path, self.headers, payload))
        self.server.gate.wait(1)
        self.send_response(self.server.status)
        if self.server.status == 307:
            self.send_header("Location", "/unexpected")
        self.end_headers()
        self.wfile.write('{"text":"本地测试"}'.encode())


@unittest.skipUnless(HAS_NUMPY, "requires numpy")
class CloudTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.wav"
        with wave.open(str(self.path), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(b"\x01\x10" * 3200)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        self.server.received = []
        self.server.status = 200
        self.server.gate = Event()
        self.server.gate.set()
        Thread(target=self.server.serve_forever, args=(0.03,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.gate.set)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/audio/transcriptions"

    @patch.dict("os.environ", {"MOCK_ASR_KEY": "local-fixture"})
    def test_in_memory_upload_and_no_redirect(self):
        cloud = CloudHearing(self.url, "fixture", "MOCK_ASR_KEY")
        self.assertEqual(cloud.transcribe_wav(self.path, Event()), "本地测试")
        path, headers, body = self.server.received[0]
        self.assertEqual(path, "/v1/audio/transcriptions")
        self.assertEqual(headers["Authorization"], "Bearer local-fixture")
        self.assertIn(b'filename="utterance.wav"', body)
        self.assertIn(b"RIFF", body)
        self.assertNotIn(str(self.path).encode(), body)
        self.server.status = 307
        with self.assertRaises(RuntimeError):
            cloud.transcribe_wav(self.path, Event())
        self.assertEqual(len(self.server.received), 2)

    def test_cloud_timeout(self):
        self.server.gate.clear()
        cloud = CloudHearing(self.url, "fixture")
        cloud.timeout = 0.1
        with self.assertRaisesRegex(RuntimeError, "超时"):
            cloud.transcribe_wav(self.path, Event())


@unittest.skipUnless(HAS_NUMPY and find_spec("sherpa_onnx") and
                     (MODEL_DIR / "model.int8.onnx").is_file(), "requires local ASR model")
class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.local = Hearing()

    def test_public_chinese_audio(self):
        text = self.local.transcribe_wav(MODEL_DIR / "test_wavs" / "zh.wav", Event())
        self.assertIn("时间早上", text)
        self.assertIn("下午", text)

    @unittest.skipUnless(SPEECH.is_file(), "requires robot-speech.exe")
    def test_local_sapi_to_wav_only(self):
        with TemporaryDirectory() as folder:
            for i, text in enumerate(("你看到了什么", "今天天气怎么样", "你好妮薇娅")):
                path = Path(folder) / f"input-{i}.wav"
                subprocess.run([str(SPEECH), "--wav", str(path)], input=text.encode(),
                               timeout=15, check=True)
                result = self.local.transcribe_wav(path, Event())
                if i == 2:
                    self.assertTrue(matches_wake_word(result), result)
                else:
                    self.assertIn(text, result)


if __name__ == "__main__":
    unittest.main()
