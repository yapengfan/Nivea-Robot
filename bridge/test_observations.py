"""No camera access. Replace the sole camera generator before granting access."""
from threading import Event
from unittest.mock import patch, Mock
import time
import unittest

import numpy as np
from native import Native
import observations as o


def target(name="猫", label="cat", x=.75, confidence=.85):
    return dict(name=name, label=label, confidence=confidence, box=[x-.1, .4, x+.1, .6])


class ObservationTests(unittest.TestCase):
    def setUp(self):
        guard = patch("sight.camera_frames", side_effect=AssertionError("camera disabled"))
        self.capture = guard.start()
        self.addCleanup(guard.stop)
        self.t = 0.
        self.native = Native(clock=lambda: self.t)
        self.addCleanup(self.native.close)
        self.report, self.detector = Mock(), Mock()
        self.detector.faces.return_value = []
        self.detector.analyze.return_value = [target()]
        self.eyes = o.Vision(self.native, self.report, self.detector, lambda: self.t)
        self.addCleanup(self.eyes.close)

    def wait(self, condition):
        until = time.monotonic() + 3
        while time.monotonic() < until:
            self.eyes.tick(self.native.command("info")["state"])
            if condition():
                return
            time.sleep(.01)
        self.fail(self.eyes.status)

    def test_one_shot_consumed_expires(self):
        self.capture.side_effect = lambda device, cancel: iter_frames(cancel)
        self.eyes.start("once", 0)
        self.wait(self.eyes.recent)
        self.assertEqual("0", self.native.command("pose")["vision"])
        self.assertEqual("50", self.native.command("pose")["gaze_x"])
        self.assertIn("右边", o.describe(self.eyes.recent(), "东西在你左边还是右边？"))
        self.assertIn("手机", o.describe(self.eyes.recent(), "手机在哪里"))
        self.assertNotIn("猫", o.describe(self.eyes.recent(), "左边有什么"))
        self.assertNotIn("猫", o.describe(self.eyes.recent(), "我在你左边还是右边"))
        self.t = 15
        self.assertIsNone(self.eyes.recent())

    def test_simulated_and_stale(self):
        self.eyes.start("test", "circle")
        self.wait(self.eyes.recent)
        self.assertIn("合成测试图", o.describe(self.eyes.recent(), "你看到了什么"))
        self.eyes.start("test", "square")
        self.t = 10
        self.eyes.tick("awake")
        self.assertIsNone(self.eyes.recent())
        self.assertIsNone(self.eyes.active)
        self.capture.assert_not_called()

    def test_weak_dark_and_disconnect(self):
        self.capture.side_effect = lambda device, cancel: iter_frames(cancel)
        self.detector.analyze.return_value = [target(confidence=.32)]
        self.eyes.start("once", 0)
        self.wait(self.eyes.recent)
        self.assertIsNone(self.eyes.recent().target)
        self.detector.analyze.side_effect = ValueError("太暗")
        self.eyes.start("once", 0)
        self.wait(self.eyes.recent)
        self.assertIn("太暗", o.describe(self.eyes.recent(), "你看到了什么"))
        self.capture.side_effect = RuntimeError("已断开")
        self.eyes.start("live", 6)
        self.wait(lambda: not self.eyes.active)
        self.assertIsNone(self.eyes.recent())
        self.assertEqual("已断开", self.eyes.status)

    def test_person_enters_leaves_and_sleep_releases(self):
        closed = Event()
        def frames(device, cancel):
            try:
                for i in range(5):
                    yield i
                cancel.wait(3)
            finally:
                closed.set()
        self.capture.side_effect = frames
        self.detector.analyze.side_effect = lambda i: [target("人", "person")] if i < 2 else []
        self.eyes.start("live", 0)
        self.wait(lambda: self.report.call_count >= 2)
        self.assertEqual([("presence", True), ("presence", False)],
                         [call.args for call in self.report.call_args_list])
        self.native.command("sleep")
        self.eyes.tick("sleeping")
        self.assertTrue(closed.wait(1))
        self.assertIsNone(self.eyes.recent())

    def test_switch_grants(self):
        first_entered, first_closed = Event(), Event()
        def frames(device, cancel):
            if device == 1:
                first_entered.set()
                cancel.wait(2)
                time.sleep(.05)
                first_closed.set()
            else:
                if not first_closed.is_set():
                    raise ValueError("concurrent open")
                yield 0
        self.capture.side_effect = frames
        self.eyes.start("live", 1)
        self.assertTrue(first_entered.wait(2))
        self.eyes.start("once", 2)
        self.wait(self.eyes.recent)
        self.assertEqual("once", self.eyes.recent().source)

    def test_position_hysteresis(self):
        old = target()
        chosen = o.primary([target(x=.2, confidence=.99), target(x=.76, confidence=.7)], old)
        self.assertGreater(o.center(chosen)[0], 0)
        self.assertEqual("face", o.primary([old, target("人脸", "face")], old)["label"])

    def test_real_dark_and_blank(self):
        detector = o.sight.Detector()
        with self.assertRaises(ValueError):
            detector.analyze(np.zeros((200, 250, 3), np.uint8))
        self.assertFalse(detector.analyze(np.full((200, 250, 3), 183, np.uint8)))


def iter_frames(cancel):
    if not cancel.is_set():
        yield 1


if __name__ == "__main__":
    unittest.main()
