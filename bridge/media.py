"""In-memory CoreS3 media protocol, paired with include/robot/media.hpp."""

from enum import IntEnum
from io import BytesIO
import struct
import wave
from zlib import crc32


class Kind(IntEnum):
    MICROPHONES = 1
    SPEAKER = 2
    FRAME = 3
    PROXIMITY = 4


CHUNK = 1024
RATE = 16000
FRAME_SIZE = 320 * 240 * 2
HEADER = struct.Struct("<2sBBIIHH")
OVERHEAD = HEADER.size + 4
TTL = {Kind.MICROPHONES: 8000, Kind.SPEAKER: 60000, Kind.FRAME: 10000, Kind.PROXIMITY: 2000}


def _valid(kind, data, last, index):
    n = len(data)
    if not 0 < n <= CHUNK or (not last and n != CHUNK):
        return False
    total = index * CHUNK + n
    if kind == Kind.FRAME:
        return total == FRAME_SIZE if last else total < FRAME_SIZE
    if kind == Kind.PROXIMITY:
        return last and n == 4 and data[1] < 8 and data[2] <= 100 and data[3] <= 1
    stride = 4 if kind == Kind.MICROPHONES else 2
    limit = RATE * stride * TTL[kind] // 1000
    return n % stride == 0 and (total <= limit if last else total < limit)


class Pipe:
    """Keep one instance per kind and direction; only trusted code calls grant."""

    def __init__(self, kind):
        self.kind = Kind(kind)
        self._session = self._ticket = self._started = self._index = 0

    def grant(self, session, ticket, now):
        if not 0 < session <= 0xffffffff or not self._ticket < ticket <= 0xffffffff:
            raise ValueError("无效的会话或已使用的授权编号。")
        self._session, self._ticket, self._started = session, ticket, now
        self._index = 0

    def revoke(self):
        self._session = 0

    def live(self, session, now):
        if session != self._session or (now - self._started) & 0xffffffff >= TTL[self.kind]:
            self.revoke()
        return bool(self._session)

    def _advance(self, last):
        if last:
            self.revoke()
        else:
            self._index += 1

    def send(self, session, now, data: bytes, last: bool) -> bytes:
        if not self.live(session, now) or not _valid(self.kind, data, last, self._index):
            raise ValueError("媒体未获授权、授权过期或内容无效。")
        tag = int(self.kind) | (0x80 if last else 0)
        body = HEADER.pack(b"NR", 1, tag, session, self._ticket, self._index, len(data)) + data
        self._advance(last)
        return body + struct.pack("<I", crc32(body))

    def receive(self, session, now, packet: bytes) -> tuple[bytes, bool]:
        if not self.live(session, now):
            raise ValueError("媒体未获授权或授权已过期。")
        if not OVERHEAD < len(packet) <= OVERHEAD + CHUNK:
            raise ValueError("媒体包长度无效。")
        magic, version, tag, sid, ticket, index, size = HEADER.unpack_from(packet)
        data, last = packet[HEADER.size:-4], bool(tag & 0x80)
        if (magic != b"NR" or version != 1 or tag & 0x7f != self.kind or sid != self._session
                or ticket != self._ticket or index != self._index or size != len(data)
                or crc32(packet[:-4]) != struct.unpack("<I", packet[-4:])[0]
                or not _valid(self.kind, data, last, index)):
            raise ValueError("媒体包会话、顺序、校验或格式不匹配。")
        self._advance(last)
        return data, last

    def receive_frame(self, packets, current_session, clock_ms) -> bytes:
        """Return one complete authorized frame, never partial image bytes."""
        if self.kind != Kind.FRAME:
            raise ValueError("此通道不是画面输入。")
        frame = bytearray()
        try:
            for packet in packets:
                data, last = self.receive(current_session(), clock_ms(), packet)
                frame.extend(data)
                if last and len(frame) == FRAME_SIZE:
                    return bytes(frame)
            raise ValueError("未收到完整画面。")
        finally:
            self.revoke()


def microphone_wav(stereo: bytes) -> bytes:
    """Average the two channels into a mono PCM16 WAV, without opening a file."""
    if not 0 < len(stereo) <= RATE * 8 * 4 or len(stereo) % 4:
        raise ValueError("双麦 PCM 数据长度无效。")
    mono = bytearray(len(stereo) // 2)
    for i, (a, b) in enumerate(struct.iter_unpack("<hh", stereo)):
        struct.pack_into("<h", mono, 2 * i, (a + b) // 2)
    result = BytesIO()
    with wave.open(result, "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes(mono)
    return result.getvalue()


def rgb888(frame: bytes) -> bytes:
    if len(frame) != FRAME_SIZE:
        raise ValueError("画面必须是完整的 320×240 RGB565 小端数据。")
    rgb = bytearray(320 * 240 * 3)
    for i, (pixel,) in enumerate(struct.iter_unpack("<H", frame)):
        rgb[3 * i] = (pixel >> 11) * 255 // 31
        rgb[3 * i + 1] = ((pixel >> 5) & 63) * 255 // 63
        rgb[3 * i + 2] = (pixel & 31) * 255 // 31
    return bytes(rgb)
