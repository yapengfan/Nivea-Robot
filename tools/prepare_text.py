"""Optional Qwen GGUF. Download on explicit request only."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from local_chat import FILE, verify

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--download", action="store_true")
    if p.parse_args().download and not FILE.exists():
        FILE.parent.mkdir(parents=True, exist_ok=True)
        part = FILE.with_suffix(".gguf.part")
        url = "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/" + FILE.name
        subprocess.run(["curl.exe", "-fSL", "--proto", "=https", "--retry", "2", "-C", "-",
                        "--max-time", "1200", "-o", str(part), url + "?download=true"], check=True)
        verify(part)
        part.replace(FILE)
    verify()
    print("Qwen2.5-1.5B Q4_K_M verified.")
