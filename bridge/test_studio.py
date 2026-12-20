"""End-to-end Windows tests. Only temporary data, sample files and muted WAV synthesis."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
import time
import gc
import tkinter as tk
import unittest
import wave

from local_chat import FILE, LOCAL, RULES
from native import Native
from pc_events import Scope
from sample_audio import synthesize
from studio import Studio


class StudioTests(unittest.TestCase):
    def setUp(self):
        # Previous Tk trees must be finalized on the Tcl owner before the
        # following test can start a new inference thread.
        gc.collect()
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.temp = Path(stack.enter_context(TemporaryDirectory()))
        self.forbidden = []
        for function in ("hearing._audio", "conversation.play", "sight.camera_frames",
                         "pc_events.sample", "dialogue.Models._post"):
            blocker = stack.enter_context(patch(function, side_effect=AssertionError(function)))
            self.forbidden.append(blocker)
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = Studio(self.root, self.temp)
        self.addCleanup(self.app.close)
        self.talk = self.app.talk
        self.talk.speak = False
        self.app._model(RULES)
        self.states = set()
        self.errors = []
        self.root.report_callback_exception = lambda ty, exc, tb: self.errors.append(str(exc))

    def tearDown(self):
        for guard in self.forbidden:
            guard.assert_not_called()
        self.assertFalse(self.errors)
        self.assertFalse(hasattr(self.app, "last_error"), getattr(self.app, "last_error", ""))

    def until(self, ready, seconds=25):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            self.states.add(self.talk.info["state"])
            if ready():
                return
            time.sleep(.008)
        self.fail((self.talk.status, self.app.vision.status, self.app.chat.get("1.0", "end")))

    def test_pages_sample_and_reconnect(self):
        a = self.app
        self.assertEqual(6, len(a.tabs.tabs()))
        for tab in a.tabs.tabs():
            a.tabs.select(tab)
            self.root.update()
        self.assertEqual((320, 240), (a.image.width(), a.image.height()))
        self.assertIsNone(a.pc.poller.worker)
        self.assertFalse(a.vision.active)
        self.assertFalse(self.talk.turn or self.talk.watcher)
        a._example()
        self.until(a.vision.recent)
        self.assertIsNotNone(a.vision.ppm)
        a._sample()
        self.until(lambda: not self.talk.turn)
        q, answer = self.talk.history[-1]
        self.assertIn("什么", q)
        self.assertIn("杯子", answer)
        self.assertFalse(self.talk.memory.recent())
        a._mute()
        a.reconnect()
        self.assertIsNone(a.vision.recent())
        self.assertEqual("1", a.native.command("info")["muted"])
        self.talk.text("你看到了什么？")
        self.until(lambda: not self.talk.turn)
        self.assertIn("没有有效画面", self.talk.history[-1][1])

    def test_spoken_todo_and_ink_offline(self):
        a = self.app
        audio = synthesize(self.temp/"task.wav", "添加待办，明天复习英语。")
        self.talk.wav(audio)
        self.until(lambda: not self.talk.turn)
        self.assertFalse(a.robot.items("todo"))
        a.companion.grant_tasks = True
        a.ink.set_online(False)
        self.talk.wav(audio)
        self.until(lambda: not self.talk.turn)
        task, = a.robot.items("todo")
        self.assertIn("复习英语", task["text"])
        self.assertFalse(a.ink.rows())
        a.ink.set_online(True)
        self.assertIn("复习英语", a.ink.rows()[0])
        a.tabs.select(a.shared)
        self.root.update()
        a.shared.refresh()
        self.assertIn("复习英语", a.shared.display.get(0))
        a.ink.update(task["id"], task["version"], task["text"], "done")
        self.assertEqual("done", a.robot.items("todo")[0]["status"])
        self.assertFalse(a.shared.recall(LOCAL))
        a.service.set_policy(LOCAL, ["todo"])
        self.assertIn("复习英语", a.shared.recall(LOCAL))
        self.assertFalse(a.shared.recall("elsewhere"))
        a.service.set_policy(LOCAL, [])
        self.assertFalse(a.shared.recall(LOCAL))

    def test_saved_memory_and_session_are_separate(self):
        self.talk.save_history = True
        self.talk.text("我叫小明。")
        self.until(lambda: not self.talk.turn)
        self.talk.text("我叫什么名字？")
        self.until(lambda: not self.talk.turn)
        self.assertIn("小明", self.talk.history[-1][1])
        self.app._clear()
        self.assertEqual("", self.talk.nickname)
        self.assertFalse(self.talk.history)
        self.assertEqual(2, len(self.talk.memory.recent()))
        self.assertFalse(self.app.robot.items("memory"))

    def test_pc_cooldown_and_sleep_policy(self):
        a = self.app
        now = [0.]
        old = a.native
        a.native = a.vision.native = self.talk.native = Native(clock=lambda: now[0])
        old.close()
        a.companion.command = a.native.command
        a.companion.clock = lambda: now[0]
        a.companion.share_events = True
        pc = a.pc.events
        pc.clock, pc.last = a.companion.clock, 0
        pc.configure(Scope(feedback=True, scenes=True, stats=True))
        pc.start("study", 1)
        self.assertEqual("study", a.native.command("pose")["activity"])
        now[0] = 46
        self.talk.tick()
        self.assertEqual("sleeping", self.talk.info["state"])
        now[0] = 60
        pc.tick()
        self.assertEqual("happy", a.native.command("info")["state"])
        self.assertEqual(60, pc.study)
        self.assertIn("1 分钟学习", a.robot.items("focus")[0]["text"])
        now[0] = 62
        a.companion.pc("pc", dict(type="focus_end", text="第二次提示"))
        self.assertEqual("awake", a.native.command("info")["state"])
        self.talk.sleep()
        now[0] = 120
        pc.submit(100)
        self.assertEqual("sleeping", a.native.command("info")["state"])
        self.talk.sleep()
        a.companion.settings("dnd", 5, 10)
        pc.submit(100)
        self.assertEqual("awake", a.native.command("info")["state"])

    def test_hold_f2_ignores_repeat_and_finishes_once(self):
        entered = Event()
        def listen(device, cancel, finish, level, stage):
            stage("recording")
            entered.set()
            if not finish.wait(2):
                raise ValueError("no release")
            stage("recognizing")
            return "你好"
        self.talk.hearing.listen = listen
        self.app._ptt_start()
        self.assertTrue(entered.wait(2))
        first = self.talk.turn
        self.app._ptt_start()
        self.assertIs(first, self.talk.turn)
        self.assertFalse(first.finish.is_set())
        self.app.f2_press = (time.monotonic() - 1, first)
        self.app._ptt_end()
        self.until(lambda: not self.talk.turn)
        self.assertEqual(len(self.talk.history), 1)

    def test_esc_discards_pending_double_tap(self):
        n = self.app.native
        now = [0.]
        n.clock, n.start = lambda: now[0], 0.
        for now[0], event in [(0., "down"), (.070, "up"), (.160, "down"), (.230, "up")]:
            n.command(event)
        now[0] = .232
        self.app.stop()
        now[0] = .266
        self.talk.tick()
        self.assertIsNone(self.talk.turn)
        self.assertEqual("awake", self.talk.info["state"])

    def test_stale_callback_even_when_session_id_repeats(self):
        self.talk.text("你好")
        old = self.talk.turn
        self.app.reconnect()
        self.talk.text("现在几点了")
        self.assertEqual(old.session, self.talk.turn.session)
        self.talk.events.put((old, "answer", "迟到"))
        self.until(lambda: not self.talk.turn)
        self.assertEqual(1, len(self.talk.history))
        self.assertNotIn("迟到", self.talk.history[-1][1])

    def test_late_visual_reasoning_after_revoke(self):
        self.app._model(LOCAL)
        self.app._example()
        self.until(self.app.vision.recent)
        release = Event()
        self.addCleanup(release.set)
        self.talk.local.reply = lambda *args: release.wait(5) and "旧画面"
        self.talk.text("介绍一下你看到的物体。")
        self.app.vision.stop()
        release.set()
        self.until(lambda: not self.talk.turn)
        self.assertIn("失效", self.talk.history[-1][1])

    @unittest.skipUnless(FILE.is_file(), "Optional local chat model")
    def test_photo_voice_local_model_and_sapi_wave(self):
        # A real WAV goes through ASR. Real text inference and synthesis run
        # on worker threads. Only the playback timing notification is faked.
        a = self.app
        a._model(LOCAL)
        self.talk.speak = True
        path = self.temp/"answer.wav"
        written, release = Event(), Event()
        self.addCleanup(release.set)
        def silent(text, options, cancel, started):
            synthesize(path, text)
            written.set()
            started()
            release.wait(3)
        self.talk.play = silent
        source = synthesize(self.temp/"prompt.wav", "介绍一下你看到的物体。")
        a._example()
        self.until(a.vision.recent)
        self.assertEqual("cup", a.vision.recent().target["label"])
        self.talk.wav(source)
        self.states.add(self.talk.info["state"])
        self.until(lambda: written.is_set() and self.talk.info["state"] == "speaking")
        self.assertIsNotNone(self.talk.local.model)
        self.assertIn("杯子", self.talk.history[-1][1])
        self.assertNotIn("失效", self.talk.history[-1][1])
        self.assertNotIn("装满了", self.talk.history[-1][1])
        with wave.open(str(path), "rb") as audio:
            self.assertGreater(audio.getnframes(), 5000)
        release.set()
        self.until(lambda: not self.talk.turn)
        self.assertTrue({"listening", "thinking", "speaking", "awake"} <= self.states)
        print("Photo + WAV + Qwen + SAPI WAV", self.talk.history[-1])


if __name__ == "__main__":
    unittest.main()
