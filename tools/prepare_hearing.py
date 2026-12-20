"""Install or check the pinned SenseVoice int8 weights. No runtime downloads."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from hearing import MODEL_DIR as TARGET, WEIGHTS, sha

NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + NAME + ".tar.bz2"
# Release digest published by k2-fsa/sherpa-onnx in the GitHub assets API.
ARCHIVE_SHA = "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e"
FILES = {
    **WEIGHTS,
    "LICENSE": "221c6df10b0931a5629adad671ea48fb7747e034c414b6d2bfa275bc3dd4ea17",
    "README.md": "763991a00edaea534ab36bf1b7cf89e61e911666dcfabbba71f91f9f7c593a63",
    "test_wavs/zh.wav": "b77f1794fe374a0ba1ee1dc458bfaf9349496cbbfc32780c50ba3c5a7ad8e373",
}


def download(archive):
    if shutil.which("curl.exe"):
        subprocess.run(["curl.exe", "--fail", "--location", "--proto", "=https",
                        "--retry", "2", "--max-time", "300", "--output", str(archive),
                        URL], check=True)
    else:
        with urllib.request.urlopen(URL, timeout=60) as stream, archive.open("wb") as target:
            shutil.copyfileobj(stream, target)


def install(archive, staging):
    if sha(archive) != ARCHIVE_SHA:
        raise ValueError("模型压缩包 SHA-256 不匹配，已停止安装。")
    with tarfile.open(archive, "r|bz2") as bundle:
        for entry in bundle:
            name = entry.name.removeprefix(NAME + "/")
            if name not in FILES or not entry.isfile() or entry.name != NAME + "/" + name:
                continue
            dest = staging / name
            dest.parent.mkdir(exist_ok=True)
            with bundle.extractfile(entry) as source, dest.open("xb") as output:
                shutil.copyfileobj(source, output)
    for name, expected in FILES.items():
        if sha(staging / name) != expected:
            raise ValueError(f"模型文件校验失败 {name}")
    for name in FILES:
        dest = TARGET / name
        dest.parent.mkdir(exist_ok=True)
        (staging / name).replace(dest)


def main():
    parser = argparse.ArgumentParser(description="安装离线普通话模型或核对本地文件")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只核对 SHA-256，不联网")
    mode.add_argument("--archive", type=Path, help="使用已经下载的官方 tar.bz2")
    args = parser.parse_args()
    if not all((TARGET / name).is_file() and sha(TARGET / name) == expected
               for name, expected in FILES.items()):
        if args.check:
            raise ValueError("本机模型不完整或校验失败，请运行 tools/prepare_hearing.py。")
        TARGET.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TARGET) as folder:
            staging = Path(folder)
            archive = args.archive or staging / "model.tar.bz2"
            if not args.archive:
                download(archive)
            install(archive, staging)
    print(f"SenseVoice int8 SHA-256 OK ({len(FILES)} files)")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as error:
        sys.exit(str(error))
