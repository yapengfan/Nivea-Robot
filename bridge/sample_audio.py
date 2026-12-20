"""Deterministic audio fixtures. Does not open a microphone or the speakers."""
import subprocess
import tempfile
from pathlib import Path

from native import SPEECH
from voice_io import HIDDEN

_samples = None


def synthesize(path, text):
    subprocess.run([SPEECH, "--wav", str(path.resolve())], input=text.encode("utf-8"),
                   capture_output=True, timeout=10, check=True, creationflags=HIDDEN)
    return path


def question_wave():
    global _samples
    if _samples is None:
        _samples = tempfile.TemporaryDirectory(prefix="nivea-demo-")
    file = Path(_samples.name)/"question.wav"
    return file if file.is_file() else synthesize(file, "你看到了什么？")
