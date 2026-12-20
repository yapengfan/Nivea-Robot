"""Exercise the complete local desktop distribution. Never activates real AV devices."""
import argparse
from pathlib import Path
import os
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CPP = ("gesture_tests", "runtime_tests", "face_tests", "media_tests", "ltr_tests")
SUITES = ("tests/cli_tests.py", "tests/windows_tests.py", "tests/speech_options.py",
          "tests/shared_tests.py", "bridge/test_bridge.py", "bridge/test_serial_link.py",
          "bridge/test_media.py", "bridge/test_conversation.py", "bridge/test_hearing.py",
          "bridge/test_sight.py", "bridge/test_observations.py", "bridge/test_pc_events.py",
          "bridge/test_local_memory.py", "bridge/test_studio.py")


def run(name, cmd):
    p = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=125)
    output = p.stdout.decode("utf-8", "replace")
    if p.returncode or "Exception ignored" in output or "Traceback (most recent" in output:
        print(output)
        raise SystemExit(f"{name} failed ({p.returncode})")
    return output


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--ink", type=Path, help="Original Ink 0.1.14 Windows Bridge ZIP")
    args = p.parse_args()
    for name in CPP:
        print(run(name, [ROOT / "build" / (name + ".exe")]).strip(), flush=True)
    total = skipped = 0
    for suite in SUITES:
        output = run(suite, [sys.executable, "-B", suite, "-v"])
        count = int(re.search(r"Ran (\d+) tests?", output)[1])
        omit = re.search(r"skipped=(\d+)", output)
        skipped += int(omit[1]) if omit else 0
        total += count
        print(f"{suite:35} {count:2d}  " + ("see skipped cases" if omit else "OK"), flush=True)
        for line in output.splitlines():
            if "skipped " in line or line.startswith("Photo + WAV"):
                print(line)
    if args.ink:
        print(run("Ink 0.1.14", ["py", "-3", "-B", "tests/ink_compat.py", args.ink.resolve()]))
    print(f"{len(CPP)} C++ suites. Python passed {total - skipped}/{total}, skipped {skipped}.")
