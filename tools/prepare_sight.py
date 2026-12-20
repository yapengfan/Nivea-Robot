"""Offline verification by default. Only --download fetches missing public assets."""

import argparse
import hashlib
from pathlib import Path
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))
from sight import MODELS, MODEL_HASHES, YOLO, YUNET


REV = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
ZOO = f"opencv/opencv_zoo/{REV}/models"
SAMPLES = "https://raw.githubusercontent.com/scikit-image/scikit-image/v0.23.2/skimage/data"


def assets():
    for folder, model, license_hash in (
        ("object_detection_yolox", YOLO, "0ec3668d3274bcf29e8a29e9576d5a2cd96fc78d3c5bec4387355a796e5d9088"),
        ("face_detection_yunet", YUNET, "c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958"),
    ):
        yield (MODELS / model, MODEL_HASHES[model],
               f"https://media.githubusercontent.com/media/{ZOO}/{folder}/{model}")
        yield (MODELS / (folder + "-LICENSE.txt"), license_hash,
               f"https://raw.githubusercontent.com/{ZOO}/{folder}/LICENSE")
    for filename, digest in (
        ("astronaut.png", "88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5"),
        ("coffee.png", "cc02f8ca188b167c775a7101b5d767d1e71792cf762c33d6fa15a4599b5a8de7"),
        ("chelsea.png", "596aa1e7cb875eb79f437e310381d26b338a81c2da23439704a73c4651e8c4bb"),
    ):
        yield ROOT / "tests" / "samples" / "vision" / filename, digest, f"{SAMPLES}/{filename}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="fetch missing assets only")
    args = parser.parse_args()
    errors = 0
    for path, digest, url in assets():
        try:
            if not path.exists() and args.download:
                with urllib.request.urlopen(url, timeout=100) as response:
                    data = response.read(40 * 1024 * 1024)
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError("download checksum mismatch")
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as target:
                    target.write(data)
            with path.open("rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                    raise ValueError("checksum mismatch, existing file left intact")
            print("OK", digest, path.name)
        except (ValueError, OSError) as exc:
            print("FAILED", path.name, exc, file=sys.stderr)
            errors += 1
    return int(errors != 0)


if __name__ == "__main__":
    sys.exit(main())
