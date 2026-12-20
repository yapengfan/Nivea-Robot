"""Private local handoff archives. Never include the user's data, credentials or venv."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED
from hashlib import file_digest
import os

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
NAME = "Nivea-Robot"
ARTIFACTS = (
    "robot-desktop.dll", "robot-preview.exe", "robot-simulator.exe", "robot-speech.exe",
    "gesture_tests.exe", "runtime_tests.exe", "media_tests.exe", "ltr_tests.exe", "face_tests.exe",
)
MODELS = (
    "asr/LICENSE", "asr/README.md", "asr/model.int8.onnx", "asr/tokens.txt", "asr/test_wavs/zh.wav",
    "vision/object_detection_yolox_2022nov.onnx", "vision/object_detection_yolox-LICENSE.txt",
    "vision/face_detection_yunet_2023mar.onnx", "vision/face_detection_yunet-LICENSE.txt",
    "text/LICENSE", "text/qwen2.5-1.5b-instruct-q4_k_m.gguf",
)


def manifest(full):
    entries = {}
    for folder in ("tools", "bridge", "src", "include", "tests", "docs"):
        for p in sorted((ROOT / folder).rglob("*")):
            if (p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts
                    and p.suffix in (".h", ".hpp", ".py", ".cpp", ".md", ".ps1", ".png", ".txt")):
                entries[p.relative_to(ROOT).as_posix()] = p
    for f in ("README.md", "platformio.ini", ".gitignore", "requirements.txt", "Start-Chat.cmd",
              "Start-Nivea.cmd", "Setup-Nivea.cmd", "Verify-Nivea.cmd"):
        entries[f] = ROOT / f
    for f in ARTIFACTS:
        entries["build/" + f] = ROOT / "build" / f
    for name in ("m5stack-cores3", "cores3-audio-bench", "esp32-s3-devkitc-1"):
        binpath = ROOT/".pio"/"build"/name/"firmware.bin"
        entries[f"firmware-images/{name}/firmware.bin"] = binpath
    if full:
        for f in MODELS:
            entries["models/" + f] = ROOT / "models" / f
        wheels = sorted((ROOT / "build/offline-wheels").glob("*.whl"))
        if len(wheels) != 14:
            raise ValueError("Expected 14 local wheels")
        for p in wheels:
            entries["offline-wheels/" + p.name] = p
    return entries


def package(full):
    file = DIST / (NAME + ("-Windows-Offline.zip" if full else "-Windows-Slim.zip"))
    tmp = file.with_suffix(".zip.partial")
    sums = []
    with ZipFile(tmp, "w", allowZip64=True) as z:
        for path, origin in manifest(full).items():
            if origin.is_symlink() or ROOT not in origin.resolve().parents:
                raise ValueError(str(origin))
            with origin.open("rb") as stream:
                sums.append(file_digest(stream, "sha256").hexdigest() + "  " + path)
            method = ZIP_STORED if origin.suffix in (".gguf", ".whl", ".onnx", ".png") else ZIP_DEFLATED
            z.write(origin, NAME + "/" + path, method)
        z.writestr(NAME + "/SHA256SUMS.txt", "\n".join(sums) + "\n")
    with ZipFile(tmp) as z:
        failed = z.testzip()
        if failed:
            raise ValueError(failed)
    os.replace(tmp, file)
    with file.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    print(file.name, file.stat().st_size, len(sums), digest, flush=True)
    return digest + "  " + file.name


if __name__ == "__main__":
    DIST.mkdir(exist_ok=True)
    lines = [package(False), package(True)]
    (DIST/"SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf8")
