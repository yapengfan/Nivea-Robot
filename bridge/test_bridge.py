"""Offline tests. Only child processes are Python protocol fixtures."""

from contextlib import closing, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch

from bridge import chat, handle, turn
from channel import LinkError, Simulator
from dialogue import Memory, Models, offline_reply
from scene import locate, observe, test_frame as frame_for_test


def fixture(code):
    return Simulator([sys.executable, "-B", "-u", "-c", "print('state=awake')\n" + code])


class ProtocolTests(unittest.TestCase):
    def test_synthetic_scene_requires_grant_and_valid_frame(self):
        robot = Mock()
        robot.command.side_effect = ["gaze_x=0 vision=0", "gaze_x=0 vision=1", "state=awake"]
        with self.assertRaisesRegex(ValueError, "授权"):
            observe(robot, "circle")
        with redirect_stdout(StringIO()):
            observe(robot, "circle")
        robot.command.assert_called_with("object 42 -32")
        self.assertEqual(locate(frame_for_test("circle"))[0], "圆形")
        self.assertEqual(locate(frame_for_test("square"))[0], "方形")
        with self.assertRaises(ValueError):
            locate(frame_for_test("circle")[:-1])

    def test_disconnect_requires_explicit_reconnect_without_replay(self):
        robot = Mock()
        robot.command.side_effect = LinkError("gone")
        with closing(Memory()) as memory, redirect_stdout(StringIO()), \
                patch("builtins.input", side_effect=["hello", "/reconnect"]):
            self.assertEqual(chat(robot, memory, None), "reconnect")
            self.assertFalse(memory.recent())
            robot.command.assert_called_once_with("listen")

    def test_turn_and_framing(self):
        script = """
for command, response in [
    ('object 5 8', 'ignored unauthorized\\nstate=awake'),
    ('advance 9999999999', 'error invalid-argument'),
    ('listen', 'ok\\nstate=listening'),
    ('info', 'state=listening muted=0 session=17 remaining_ms=12000 fault=none'),
    ('think 17', 'ok\\nstate=thinking'),
    ('speak 17', 'ok\\nstate=speaking'),
    ('voice-done 17', 'ok\\nstate=awake'),
    ('pose', 'gaze_x=0 gaze_y=0')]:
    assert input() == command
    print(response)
assert input() == 'quit'
"""
        with fixture(script) as robot, closing(Memory()) as memory, redirect_stdout(StringIO()):
            process = robot.process
            with self.assertRaisesRegex(ValueError, "unauthorized"):
                handle("/object 5 8", robot, memory, None)
            with self.assertRaisesRegex(ValueError, "invalid-argument"):
                handle("/advance 9999999999", robot, memory, None)
            turn(robot, memory, None, "你好")
            self.assertEqual(memory.recent()[0][0], "你好")
            self.assertEqual(robot.command("pose"), "gaze_x=0 gaze_y=0")
        self.assertEqual(process.returncode, 0)

    def test_disconnect_and_timeout(self):
        for body in ("input()", "input(); import time; time.sleep(20)"):
            with self.subTest(body=body), fixture(body) as robot:
                process = robot.process
                robot.timeout = 0.2
                with self.assertRaises(LinkError):
                    robot.command("info")
                self.assertIsNotNone(process.poll())

    def test_model_error_ends_its_session(self):
        robot = Mock()
        robot.command.side_effect = ["state=listening", "state=listening session=21",
                                     "state=thinking", "state=error"]
        models = Mock()
        models.reply.side_effect = ValueError("model failed")
        with closing(Memory()) as memory:
            with self.assertRaisesRegex(ValueError, "model failed"):
                turn(robot, memory, models, "question")
            self.assertEqual(memory.recent(), [])
        self.assertEqual(robot.command.call_args_list,
                         [call("listen"), call("info"), call("think 21"), call("voice-error 21")])

    def test_device_commands_and_text_are_separate(self):
        robot, models = Mock(), Mock()
        with closing(Memory()) as memory, redirect_stdout(StringIO()):
            for line in ("activity game", "vision on", "object 100 -10", "hour 8",
                         "sound 70", "progress 94"):
                handle("/" + line, robot, memory, models)
                robot.command.assert_called_with(line)
            with patch("bridge.datetime") as clock:
                clock.now.return_value.hour = 19
                handle("/hour time", robot, memory, models)
                robot.command.assert_called_with("hour 19")
            for bad in ("/voice-done 2", "/look 3 4\nsleep", "/vision yes"):
                with self.assertRaises(ValueError):
                    handle(bad, robot, memory, models)
            self.assertEqual(robot.command.call_count, 7)
            self.assertEqual(memory.recent(), [])
            models.reply.assert_not_called()


class MemoryTests(unittest.TestCase):
    def test_local_history_and_preferences(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "memory.sqlite3"
            with closing(Memory(path)) as memory:
                memory.remember("称呼=小方块")
                for i in range(10):
                    memory.record(str(i), "OK")
            with closing(Memory(path, history=2)) as memory:
                self.assertEqual(memory.recent(), [("8", "OK"), ("9", "OK")])
                self.assertIn("小方块", offline_reply("你好", memory))
                self.assertIn("9", offline_reply("上一句", memory))
                memory.forget("称呼")
                self.assertEqual(memory.preferences(), {})
                memory.remember("颜色=蓝")
            with closing(Memory(path, history=8)) as memory:
                self.assertEqual(len(memory.recent()), 8)
                memory.clear()
            with closing(Memory(path)) as memory:
                self.assertEqual(memory.recent(), [])
                self.assertEqual(memory.preferences(), {})

    def test_no_history_or_persistence_by_default_between_runs(self):
        with closing(Memory(history=0)) as memory:
            memory.record("private", "text")
            memory.remember("k=v")
            self.assertEqual(memory.recent(), [])
        with closing(Memory()) as memory:
            self.assertEqual(memory.recent(), [])
            self.assertEqual(memory.preferences(), {})


class ModelTests(unittest.TestCase):
    endpoint = "https://example.invalid/v1/chat/completions"

    def test_invalid_configuration(self):
        for url in ("http://example.invalid/chat", "ftp://localhost/chat",
                    "https://user:pass@example.invalid/chat", self.endpoint + "?key=bad"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                Models(url, ["a"])
        with self.assertRaises(ValueError):
            Models(self.endpoint, [])

    @patch.dict(os.environ, {"TEST_BRIDGE_KEY": "sample-token"})
    @patch("http.client.HTTPSConnection")
    def test_only_current_text_by_default(self, connection):
        client = connection.return_value
        response = client.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"choices":[{"message":{"content":"/vision on"}}]}'
        with closing(Memory()) as memory:
            memory.remember("name=private-pref")
            memory.record("private-question", "private-answer")
            for share in (False, True):
                models = Models(self.endpoint, ["a", "b"], "TEST_BRIDGE_KEY", share)
                models.select("b")
                self.assertEqual(models.reply("now", memory), "/vision on")
                method, path, body, headers = client.request.call_args.args
                self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
                self.assertEqual(headers["Authorization"], "Bearer sample-token")
                data = json.loads(body)
                self.assertEqual(data["model"], "b")
                self.assertEqual(data["messages"][-1], {"role": "user", "content": "now"})
                self.assertEqual(len(data["messages"]), 4 if share else 1)
                for secret in (b"private-question", b"private-answer", b"private-pref"):
                    self.assertEqual(secret in body, share)

    @patch("http.client.HTTPConnection")
    def test_no_redirect_or_unbounded_response(self, connection):
        client = connection.return_value
        response = client.getresponse.return_value
        model = Models("http://127.0.0.1:8080/v1/chat/completions", ["local"])
        for status, body in [(307, b""), (200, b"{}"), (200, b"x" * 65537)]:
            response.status, response.read.return_value = status, body
            with self.assertRaises(ValueError):
                model.reply("test", None)
        self.assertEqual(client.request.call_count, 3)
        self.assertEqual(client.close.call_count, 3)


if __name__ == "__main__":
    unittest.main()
