"""In-memory packet, permission and C++ interop tests, no device access."""

from io import BytesIO
from pathlib import Path
import struct
import subprocess
import unittest
import wave

from media import CHUNK, FRAME_SIZE, Kind, Pipe, microphone_wav, rgb888


VECTORS = Path(__file__).resolve().parents[1] / "build" / "media_tests.exe"
MIC = struct.pack("<hhhh", -32768, 32767, 0x1234, 0)
SPEAKER = struct.pack("<hh", -32768, 32767)
PIXELS = b"\x00\xf8" + bytes(CHUNK - 2)
PROXIMITY = struct.pack("<HBB", 250, 50, 1)


def granted(kind, ticket=23):
    pipe = Pipe(kind)
    pipe.grant(7, ticket, 50)
    return pipe


class MediaTests(unittest.TestCase):
    @unittest.skipUnless(VECTORS.is_file(), "build C++ media_tests.exe first")
    def test_cpp_python_wire_format(self):
        lines = subprocess.check_output([str(VECTORS), "--vectors"], timeout=5).splitlines()
        self.assertEqual(len(lines), 4)
        for kind, data, line in zip(Kind, (MIC, SPEAKER, PIXELS, PROXIMITY), lines):
            with self.subTest(kind=kind):
                wire = bytes.fromhex(line.decode("ascii"))
                last = kind != Kind.FRAME
                self.assertEqual(granted(kind).send(7, 55, data, last), wire)
                self.assertEqual(granted(kind).receive(7, 56, wire), (data, last))

    def test_permission_and_rollover(self):
        pipe = Pipe(Kind.MICROPHONES)
        with self.assertRaises(ValueError):
            pipe.send(7, 0, MIC, True)
        start = 0xfffffff0
        pipe.grant(7, 3, start)
        self.assertTrue(pipe.live(7, (start + 7999) & 0xffffffff))
        self.assertFalse(pipe.live(7, (start + 8000) & 0xffffffff))
        with self.assertRaises(ValueError):
            pipe.grant(7, 3, start)
        pipe.grant(7, 4, 0)
        self.assertFalse(pipe.live(8, 1))
        self.assertFalse(pipe.live(7, 2))

    def test_reject_wrong_id_order_crc_and_duplicates(self):
        tx, rx = granted(Kind.SPEAKER), granted(Kind.SPEAKER)
        first = tx.send(7, 51, bytes(CHUNK), False)
        last = tx.send(7, 52, SPEAKER, True)
        stale = granted(Kind.SPEAKER, 21).send(7, 53, SPEAKER, True)
        other = granted(Kind.MICROPHONES).send(7, 54, MIC, True)
        for bad in (last, stale, other, first[:-1], first[:-1] + bytes([first[-1] ^ 1])):
            with self.assertRaises(ValueError):
                rx.receive(7, 55, bad)
        self.assertEqual(rx.receive(7, 56, first), (bytes(CHUNK), False))
        with self.assertRaises(ValueError):
            rx.receive(7, 57, first)
        self.assertEqual(rx.receive(7, 58, last), (SPEAKER, True))
        with self.assertRaises(ValueError):
            rx.receive(7, 59, last)

    def test_unsupported_data_and_boundaries(self):
        for kind, data in ((Kind.MICROPHONES, MIC[:2]), (Kind.SPEAKER, SPEAKER[:3]),
                           (Kind.FRAME, PIXELS), (Kind.PROXIMITY, b"\0\x08\0\0"),
                           (Kind.PROXIMITY, b"\0\0\x65\0"), (Kind.PROXIMITY, b"\0\0\0\x02")):
            with self.assertRaises(ValueError):
                granted(kind).send(7, 60, data, True)
        mic = granted(Kind.MICROPHONES)
        for _ in range(499):
            mic.send(7, 60, bytes(CHUNK), False)
        with self.assertRaises(ValueError):
            mic.send(7, 60, bytes(CHUNK), False)
        mic.send(7, 60, bytes(CHUNK), True)
        self.assertFalse(mic.live(7, 60))

    def test_single_frame_and_interruption(self):
        tx = granted(Kind.FRAME)
        count = FRAME_SIZE // CHUNK
        packets = [tx.send(7, 51, PIXELS, i == count - 1) for i in range(count)]
        rx = granted(Kind.FRAME)
        frame = rx.receive_frame(packets, lambda: 7, lambda: 52)
        self.assertEqual(frame, PIXELS * count)
        self.assertEqual(rgb888(frame)[:6], bytes((255, 0, 0, 0, 0, 0)))
        self.assertFalse(rx.live(7, 53))
        for incomplete, clock in [(packets[:-1], lambda: 53), (packets, iter([53, 10050]).__next__)]:
            rx = granted(Kind.FRAME)
            with self.assertRaises(ValueError):
                rx.receive_frame(incomplete, lambda: 7, clock)
            self.assertFalse(rx.live(7, 54))

    def test_stereo_downmix_has_no_playback(self):
        with wave.open(BytesIO(microphone_wav(MIC)), "rb") as wav:
            self.assertEqual(wav.getparams()[:4], (1, 2, 16000, 2))
            self.assertEqual(struct.unpack("<hh", wav.readframes(2)), (-1, 0x91a))


if __name__ == "__main__":
    unittest.main()
