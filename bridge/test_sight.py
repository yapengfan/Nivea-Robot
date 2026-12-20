"""Offline test data only. All camera paths use fakes without enumerating devices."""

import queue
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np
import sight

SAMPLES = sight.ROOT / "tests" / "samples" / "vision"


def _fake_worker(device, output, request, stopped):
    while request.wait() and not stopped.is_set():
        request.clear()
        output.put_nowait(np.full((32, 32, 3), device, dtype=np.uint8))


def _blocked_worker(device, output, request, stopped):
    time.sleep(12)


class VisionTests(unittest.TestCase):
    def test_local_weights_on_photos(self):
        detector = sight.Detector()
        for name, expected in [("astronaut", "person"), ("coffee", "cup"), ("chelsea", "cat")]:
            with self.subTest(photo=name):
                frame = sight.read_image(SAMPLES / (name + ".png"))
                copy = frame.copy()
                items = detector.analyze(frame)
                self.assertEqual(items[0]["label"], expected)
                self.assertGreater(items[0]["confidence"], .7)
                self.assertEqual(items, sorted(items, key=lambda i: -i["confidence"]))
                for obj in items:
                    left, top, right, bottom = obj["box"]
                    self.assertTrue(0 <= left < right <= 1 and 0 <= top < bottom <= 1)
                ppm = sight.preview_ppm(frame, items)
                self.assertNotEqual(ppm, sight.preview_ppm(frame, []))
                magic, size, maxval, data = ppm.split(b"\n", 3)
                w, h = map(int, size.split())
                self.assertEqual((magic, maxval, len(data)), (b"P6", b"255", w*h*3))
                self.assertTrue(w <= 240 and h <= 150)
                self.assertTrue(np.array_equal(frame, copy))
                self.assertEqual(len(detector.faces(frame)), int(name == "astronaut"))
        astro = sight.read_image(SAMPLES / "astronaut.png")
        pair = np.hstack((astro, astro))
        self.assertEqual(len(detector.faces(pair)), 2)
        self.assertEqual(sum(i["label"] == "person" for i in detector.analyze(pair)), 2)

    def test_invalid_and_dark(self):
        detector = sight.Detector()
        for frame in [None, np.ones((8, 8, 4)), np.zeros((80, 80, 3), dtype=np.uint8)]:
            with self.assertRaises(ValueError):
                detector.analyze(frame)
        with self.assertRaises(ValueError):
            sight.read_image(SAMPLES / "missing.png")
        with patch.dict(sight.MODEL_HASHES, {sight.YOLO: "wrong"}):
            with self.assertRaisesRegex(RuntimeError, "校验失败"):
                detector.analyze(sight.read_image(SAMPLES / "coffee.png"))

    def test_capture_failures_release_handle(self):
        for opened in (False, True):
            fake = Mock()
            handle = fake.VideoCapture.return_value
            handle.isOpened.return_value = opened
            handle.read.return_value = False, None
            request = threading.Event()
            request.set()
            output = queue.Queue(1)
            with patch.object(sight, "_dependencies", return_value=(fake, np)):
                sight._capture(3, output, request, threading.Event())
            self.assertIsInstance(output.get_nowait(), str)
            self.assertEqual(fake.VideoCapture.call_args.args[0], 3)
            handle.release.assert_called_once()

    @patch.object(sight, "_capture", _fake_worker)
    def test_camera_session_limits_and_cancel(self):
        cancel = threading.Event()
        stream = sight.camera_frames(4, cancel)
        try:
            self.assertEqual(next(stream)[0, 0, 0], 4)
            started = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, "已有"):
                next(sight.camera_frames(2, cancel))
            self.assertEqual(next(stream).shape, (32, 32, 3))
            self.assertGreaterEqual(time.monotonic() - started, .23)
            cancel.set()
            self.assertIsNone(next(stream, None))
            self.assertIsNone(next(sight.camera_frames(0, cancel), None))
        finally:
            stream.close()

    @patch.object(sight, "_capture", _blocked_worker)
    @patch.object(sight, "_frame_timeout", .12)
    def test_camera_timeout(self):
        with self.assertRaisesRegex(RuntimeError, "超时"):
            next(sight.camera_frames(1, threading.Event()))
        self.assertFalse(sight._camera_lock.locked())
        with self.assertRaises(ValueError):
            next(sight.camera_frames(-1, threading.Event()))


if __name__ == "__main__":
    unittest.main()
