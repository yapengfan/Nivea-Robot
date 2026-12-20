"""One explicitly requested local utterance. No device or model work at import."""

from collections.abc import Callable
from contextlib import contextmanager
import hashlib
import http.client
from io import BytesIO
import json
from math import log10
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
from threading import Event, Lock, Thread
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4
import wave


MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "asr"
WEIGHTS = {
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
}
MAX_SECONDS = 8
NO_SPEECH = "没有听清语音，请靠近麦克风再试一次。"


class NoSpeech(ValueError):
    """A quiet interval can be retried only by the explicitly armed wake loop."""


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _audio():
    try:
        import sounddevice
        return sounddevice
    except (ImportError, OSError) as exc:
        raise RuntimeError("麦克风组件不可用，请检查 sounddevice 和本机音频服务。") from exc


def list_microphones() -> list[tuple[int | None, str]]:
    sd = _audio()
    try:
        devices = sd.query_devices()
        apis = sd.query_hostapis()
        return [(None, "系统默认麦克风")] + [
            (i, f"{device['name']} ({apis[device['hostapi']]['name']})")
            for i, device in enumerate(devices) if device["max_input_channels"] > 0
        ]
    except Exception as exc:
        raise RuntimeError("无法列出麦克风，请检查本机音频服务。") from exc


def _check(cancel):
    if cancel.is_set():
        raise RuntimeError("本次聆听已取消。")


def _read_wav(path):
    import numpy as np
    try:
        with wave.open(str(path), "rb") as wav:
            rate, channels, frames = wav.getframerate(), wav.getnchannels(), wav.getnframes()
            if (wav.getsampwidth() != 2 or channels not in (1, 2)
                    or not 8000 <= rate <= 96000 or not 0 < frames <= 30 * rate):
                raise ValueError("请提供不超过 30 秒的 16 位单声道或双声道 PCM WAV 文件。")
            pcm = wav.readframes(frames)
            if len(pcm) != frames * 2 * channels:
                raise ValueError("WAV 音频数据不完整。")
    except (OSError, EOFError, wave.Error) as exc:
        raise ValueError("无法读取 WAV，请检查文件与音频格式。") from exc
    values = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if channels == 2:
        values = values.reshape(-1, 2).mean(axis=1)
    return rate, values


def _record(device_id, cancel, finish, on_level, on_stage):
    """PortAudio callback only copies blocks. No inference, sleeps or UI on it."""
    import numpy as np
    sd = _audio()
    queue = Queue(maxsize=25)
    overflow = Event()

    def receive(data, frames, timing, status):
        if cancel.is_set() or finish.is_set():
            return
        if status and status.input_overflow:
            overflow.set()
        try:
            queue.put_nowait(data[:, 0].copy())
        except Full:
            overflow.set()

    try:
        rate = round(sd.query_devices(device_id, "input")["default_samplerate"])
        if not 8000 <= rate <= 192000:
            raise ValueError("unsupported sample rate")
        _check(cancel)
        stream = sd.InputStream(device=device_id, samplerate=rate, blocksize=round(rate / 50),
                                channels=1, dtype="float32", callback=receive)
    except Exception as exc:
        _check(cancel)
        raise RuntimeError("无法打开所选麦克风，请检查设备和系统权限。") from exc

    chunks = []
    total = voiced = quiet = 0
    speaking = False
    try:
        _check(cancel)
        stream.start()
        deadline = monotonic() + MAX_SECONDS
        _check(cancel)
        on_stage("recording")
        while total < rate * MAX_SECONDS and monotonic() < deadline:
            _check(cancel)
            if finish.is_set():
                break
            if overflow.is_set() or not stream.active:
                raise RuntimeError("麦克风输入中断，请重新开始。")
            try:
                block = queue.get(timeout=0.03)[:rate * MAX_SECONDS - total]
            except Empty:
                continue
            total += len(block)
            chunks.append(block)
            # 60 ms above -42 dBFS arms the endpoint. Allow short pauses and
            # stop on 700 ms below -48 dBFS. Capture never goes to a file.
            db = 10 * log10(max(float(np.mean(block * block)), 1e-10))
            on_level(max(0, min(100, round((db + 60) * 2))))
            voiced = voiced + len(block) if db >= -42 else 0
            speaking = speaking or voiced >= 0.06 * rate
            quiet = quiet + len(block) if db < -48 else 0
            if speaking and quiet >= 0.7 * rate:
                break
    except (sd.PortAudioError, OSError) as exc:
        raise RuntimeError("麦克风启动或采集失败，请检查设备是否被占用。") from exc
    finally:
        try:
            stream.close()
        except (sd.PortAudioError, OSError) as exc:
            raise RuntimeError("无法正常关闭麦克风。") from exc
    _check(cancel)
    if not speaking:
        raise NoSpeech(NO_SPEECH)
    return rate, np.concatenate(chunks)


class _Utterances:
    def __init__(self):
        self._busy = Lock()

    @contextmanager
    def _session(self, cancel):
        _check(cancel)
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("上一轮聆听还未结束。")
        try:
            try:
                import numpy
            except (ImportError, OSError) as exc:
                raise RuntimeError("请在项目虚拟环境中安装 numpy。") from exc
            self._prepare()
            _check(cancel)
            yield
        finally:
            self._busy.release()

    def _prepare(self):
        pass

    def _recognize(self, rate, values, cancel):
        import numpy as np
        _check(cancel)
        if (len(values) < rate // 10 or not np.isfinite(values).all()
                or np.max(np.abs(values)) <= 0.001):
            raise NoSpeech(NO_SPEECH)
        text = self._decode(rate, values, cancel)
        _check(cancel)
        if not any(c.isalnum() for c in text):
            raise NoSpeech(NO_SPEECH)
        return text

    def transcribe_wav(self, path, cancel: Event) -> str:
        with self._session(cancel):
            return self._recognize(*_read_wav(path), cancel)

    def listen(self, device_id: int | None, cancel: Event, finish: Event,
               on_level: Callable[[int], None], on_stage: Callable[[str], None]) -> str:
        if device_id is not None and (type(device_id) is not int or device_id < 0):
            raise ValueError("请选择有效的麦克风。")
        with self._session(cancel):
            if finish.is_set():
                raise NoSpeech(NO_SPEECH)
            rate, values = _record(device_id, cancel, finish, on_level, on_stage)
            _check(cancel)
            on_stage("recognizing")
            return self._recognize(rate, values, cancel)


class Hearing(_Utterances):
    def __init__(self, model_dir=None):
        super().__init__()
        self.model_dir = Path(model_dir) if model_dir is not None else MODEL_DIR
        self._recognizer = None

    def _prepare(self):
        if self._recognizer is not None:
            return
        try:
            import sherpa_onnx
        except (ImportError, OSError) as exc:
            raise RuntimeError("请在项目虚拟环境中安装 sherpa-onnx。") from exc
        try:
            for name, expected in WEIGHTS.items():
                if sha(self.model_dir / name) != expected:
                    raise ValueError(name)
        except (OSError, ValueError) as exc:
            raise RuntimeError("本地语音模型缺失或损坏，请运行 tools/prepare_hearing.py。") from exc
        try:
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(self.model_dir / "model.int8.onnx"),
                tokens=str(self.model_dir / "tokens.txt"),
                language="zh", use_itn=True, num_threads=2, provider="cpu")
        except Exception as exc:
            raise RuntimeError("无法初始化本地普通话识别引擎。") from exc

    def _decode(self, rate, values, cancel):
        try:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(rate, values)
            self._recognizer.decode_stream(stream)
            return stream.result.text.strip()
        except Exception as exc:
            raise RuntimeError("本地普通话识别失败。") from exc


def matches_wake_word(text: str) -> bool:
    # SenseVoice often spells the name 妮维亚. Only accept a standalone wake
    # phrase, never splice ambient words into the following conversation.
    phrase = re.sub(r"[\s，。？！、,.?!]+", "", text)
    return bool(re.fullmatch(r"你好[妮尼倪][薇维威微][娅亚雅呀]", phrase))


def wait_for_wake_word(device_id, cancel, on_level, on_stage, *, hearing=None) -> bool:
    """Explicitly armed, local-only wake loop. It never invokes CloudHearing."""
    if hearing is not None and type(hearing) is not Hearing:
        raise ValueError("唤醒词只能使用本地普通话识别。")
    local = hearing or Hearing()
    while not cancel.is_set():
        try:
            text = local.listen(device_id, cancel, Event(), on_level, on_stage)
            if matches_wake_word(text):
                return not cancel.is_set()
        except NoSpeech:
            continue
        except RuntimeError:
            if not cancel.is_set():
                raise
    return False


def _multipart(rate, values, model):
    import numpy as np
    audio = BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes(np.clip(values * 32768, -32768, 32767).astype("<i2").tobytes())
    boundary = uuid4().hex
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in (("model", model), ("language", "zh"), ("response_format", "json"))
    ]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                 'filename="utterance.wav"\r\nContent-Type: audio/wav\r\n\r\n')
    return boundary, "".join(parts).encode() + audio.getvalue() + f"\r\n--{boundary}--\r\n".encode()


class CloudHearing(_Utterances):
    """Explicit opt-in only. No automatic cloud fallback after local failures."""

    timeout = 12

    def __init__(self, endpoint: str, model: str, key_env: str | None = None):
        super().__init__()
        try:
            url = urlsplit(endpoint)
            self.port = url.port
        except ValueError:
            raise ValueError("语音识别接口地址无效。") from None
        if (not url.hostname or not url.path.strip("/") or url.query or url.fragment
                or url.username is not None or "\\" in endpoint or " " in endpoint
                or not endpoint.isascii() or not endpoint.isprintable()
                or (url.scheme != "https" and not (
                    url.scheme == "http" and url.hostname in ("127.0.0.1", "::1", "localhost")))):
            raise ValueError("语音识别需要完整的 HTTPS 或本机 HTTP 地址，不能含凭据或查询参数。")
        if not model.strip() or not model.isprintable() or len(model) > 128:
            raise ValueError("请填写有效的语音识别模型名。")
        self.url, self.model = url, model
        self.key = os.environ.get(key_env) if key_env else None
        if key_env and (not self.key or not self.key.isascii() or not self.key.isprintable()):
            raise ValueError("请检查语音识别密钥环境变量。")

    def _decode(self, rate, values, cancel):
        boundary, body = _multipart(rate, values, self.model)
        headers = {"Content-Type": "multipart/form-data; boundary=" + boundary}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        finished = Event()
        result = Queue(maxsize=1)

        def post():
            # Exactly one request, no retries or redirects. Recheck after DNS
            # and the TLS handshake so a cancelled request cannot start late.
            connection = (http.client.HTTPSConnection if self.url.scheme == "https"
                          else http.client.HTTPConnection)
            client = connection(self.url.hostname, self.port, timeout=8)
            try:
                client.connect()
                if cancel.is_set() or finished.is_set():
                    return
                client.request("POST", self.url.path, body, headers)
                response = client.getresponse()
                if response.status != 200:
                    raise ValueError()
                data = response.read(65537)
                if len(data) > 65536:
                    raise ValueError()
                text = json.loads(data)["text"]
                if not isinstance(text, str) or len(text) > 2048:
                    raise ValueError()
                result.put(" ".join(text.split()))
            except Exception:
                result.put(None)  # No service response or credentials in diagnostics.
            finally:
                client.close()

        _check(cancel)
        deadline = monotonic() + self.timeout
        Thread(target=post, daemon=True).start()
        try:
            while monotonic() < deadline:
                _check(cancel)
                try:
                    text = result.get(timeout=0.05)
                except Empty:
                    continue
                if text is None:
                    raise RuntimeError("语音识别接口请求失败或响应无效。")
                return text
            raise RuntimeError("语音识别接口响应超时。")
        finally:
            finished.set()
