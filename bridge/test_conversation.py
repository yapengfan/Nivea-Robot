"""Real desktop runtime + controlled audio, clock and loopback-only model."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Thread
import time
import unittest
from unittest.mock import Mock, patch

from conversation import Conversation
from dialogue import Memory, Models
from local_chat import RULES
from native import Native


class ChatEndpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.server.body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.set()
        self.server.release.wait(2)
        body = json.dumps({"choices": [{"message": {"content": "回环响应"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ConversationTests(unittest.TestCase):
    def setUp(self):
        # No fallback to a physical input or Windows speech process in this suite.
        for target in ("hearing._audio", "voice_io.subprocess.Popen", "conversation.play"):
            guard = patch(target, side_effect=AssertionError("real device access forbidden"))
            guard.start()
            self.addCleanup(guard.stop)
        self.now = 0.0
        self.logs = []
        self.memory = Memory()
        self.addCleanup(self.memory.close)
        self.native = Native(timeouts=(1, 1, 1), clock=lambda: self.now)
        self.addCleanup(self.native.close)
        self.app = Conversation(self.native, self.memory, lambda *row: self.logs.append(row),
                                clock=lambda: self.now)
        self.addCleanup(self.app.close)
        self.app.model = RULES
        self.app.speak = False
        self.app.play = Mock()
        self.app.hearing.listen = Mock(return_value="你好")

    def until(self, check):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            self.app.tick()
            if check():
                return
            time.sleep(.003)
        self.fail((self.app.info, self.app.status, self.logs))

    def advance(self, seconds):
        self.now += seconds
        self.app.tick()

    def blocked_mic(self):
        ready = Event()

        def listen(device, cancel, finish, level, stage):
            stage("recording")
            ready.set()
            cancel.wait(2)
            return "过期录音"

        self.app.hearing.listen.side_effect = listen
        self.app.mic()
        self.assertTrue(ready.wait(2))
        self.app.tick()
        self.assertEqual(self.app.info["state"], "listening")
        return self.app.turn

    def test_interrupt_discards_all_late_callbacks(self):
        old = self.blocked_mic()
        self.app.interrupt()
        self.assertTrue(old.cancel.is_set())
        self.app.audio_thread.join(1)
        for name in ("question", "answer", "playing", "done", "error"):
            self.app.events.put((old, name, "过期回调"))
        self.app.text("你好")
        self.assertNotEqual(old.session, self.app.turn.session)
        self.until(lambda: self.app.turn is None)
        self.assertEqual(self.app.info["state"], "awake")
        self.assertEqual(len(self.app.history), 1)
        self.assertNotIn("过期", str(self.logs))

    def test_listen_deadline_and_recovery(self):
        old = self.blocked_mic()
        self.advance(1)
        self.assertIsNone(self.app.turn)
        self.assertTrue(old.cancel.is_set())
        self.assertEqual(self.app.info["fault"], "listen-timeout")
        self.advance(2)
        self.assertEqual(self.app.info["state"], "awake")
        self.assertFalse(self.app.history)

    def test_mute_interrupts_input_and_keeps_text(self):
        old = self.blocked_mic()
        self.app.speak = True
        self.app.mute()
        self.assertTrue(old.cancel.is_set())
        self.app.arm(True)
        self.app.mic()
        self.assertFalse(self.app.wake)
        self.assertIsNone(self.app.turn)
        self.app.text("你好")
        self.until(lambda: self.app.turn is None)
        self.assertTrue(self.app.history)
        self.app.hearing.listen.assert_called_once()
        self.app.play.assert_not_called()
        self.assertEqual(self.app.info["muted"], "1")

    def test_device_failure_can_be_retried(self):
        self.app.hearing.listen.side_effect = RuntimeError("模拟输入设备已断开")
        self.app.mic()
        self.until(lambda: self.app.turn is None)
        self.assertIn("输入设备已断开", self.app.status)
        self.assertEqual(self.app.info["fault"], "voice-error")
        self.advance(2)
        self.app.hearing.listen.side_effect = None
        self.app.mic()
        self.until(lambda: self.app.turn is None)
        self.assertEqual(self.app.info["fault"], "none")

    def test_continuous_mode_and_interrupt(self):
        self.app.continuous = True
        self.app.mic()
        self.until(lambda: self.app.again is not None)
        self.advance(.649)
        self.app.hearing.listen.assert_called_once()
        self.advance(.002)
        self.until(lambda: len(self.app.history) == 2)
        self.app.interrupt()
        self.advance(1)
        self.assertEqual(self.app.hearing.listen.call_count, 2)
        self.assertIsNone(self.app.again)

    def test_local_wake_does_not_send_its_phrase_to_the_selected_cloud(self):
        self.app.hearing.listen.return_value = "你好，妮维亚。"
        self.app.cloud = Mock()
        self.app.cloud.listen.return_value = "你好"
        self.app.use_cloud = True
        self.app.arm(True)
        self.until(lambda: bool(self.app.history))
        self.app.arm(False)
        self.app.hearing.listen.assert_called_once()
        self.app.cloud.listen.assert_called_once()
        self.assertEqual(self.app.history[0][0], "你好")
        self.assertNotIn("妮维亚", str(self.logs))

    def test_sleep_disarms_waiting_watcher(self):
        entered = Event()

        def listen(device, cancel, *args):
            entered.set()
            cancel.wait(2)
            return "你好妮薇娅"

        self.app.hearing.listen.side_effect = listen
        self.app.arm(True)
        self.app.tick()
        self.assertTrue(entered.wait(2))
        watcher = self.app.watcher
        self.native.command("sleep")
        self.app.tick()
        self.assertTrue(watcher.cancel.is_set())
        self.assertFalse(self.app.wake)
        self.assertIsNone(self.app.watcher)
        self.assertEqual(self.app.info["state"], "sleeping")

    def start_playback(self):
        stopped = Event()

        def play(text, options, cancel, started):
            started()
            if cancel.wait(2):
                stopped.set()

        self.app.speak = True
        self.app.play.side_effect = play
        self.app.text("你好")
        self.until(lambda: self.app.info["state"] == "speaking")
        return stopped

    def test_cancel_during_playback(self):
        stopped = self.start_playback()
        self.app.interrupt()
        self.assertTrue(stopped.wait(1))
        self.app.tick()
        self.assertEqual(self.app.info["state"], "awake")
        self.assertIsNone(self.app.turn)

    def test_speaker_timeout_stops_audio(self):
        stopped = self.start_playback()
        self.advance(1)
        self.assertTrue(stopped.wait(1))
        self.assertEqual(self.app.info["fault"], "speak-timeout")

    def loopback(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), ChatEndpoint)
        server.received, server.release = Event(), Event()
        Thread(target=server.serve_forever, args=(.03,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.release.set)
        url = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
        self.app.set_models(Models(url, ["fixture"]))
        self.app.model = next(iter(self.app.remote_names))
        return server

    def test_loopback_default_excludes_local_memory(self):
        server = self.loopback()
        server.release.set()
        self.memory.remember("偏好=仅限本地")
        self.app.history = [("私人问题", "私人回复")]
        self.app.text("测试请求")
        self.until(lambda: self.app.turn is None)
        self.assertEqual(server.body["messages"], [{"role": "user", "content": "测试请求"}])
        self.assertEqual(self.app.history[-1], ("测试请求", "回环响应"))
        self.assertEqual(self.memory.recent(), [])

    def test_late_network_reply_after_think_timeout(self):
        server = self.loopback()
        self.app.text("延迟请求")
        self.assertTrue(server.received.wait(2))
        self.advance(1)
        self.assertEqual(self.app.info["fault"], "think-timeout")
        server.release.set()
        event = self.app.events.get(timeout=2)
        self.assertTrue(event[0].cancel.is_set())
        self.app.events.put(event)
        self.advance(2)
        self.assertNotIn("回环响应", str(self.logs))
        self.assertFalse(self.app.history)

    @patch("dialogue.bounded", side_effect=TimeoutError())
    def test_model_network_timeout(self, timeout):
        self.loopback()
        self.app.text("网络等待")
        self.until(lambda: self.app.turn is None)
        timeout.assert_called_once()
        self.assertIn("超时", self.app.status)
        self.assertEqual(self.app.info["fault"], "voice-error")
        self.assertFalse(self.app.history)


if __name__ == "__main__":
    unittest.main()
