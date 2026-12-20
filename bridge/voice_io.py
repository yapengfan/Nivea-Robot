"""Windows SAPI helper. Playback is exclusive with recording and can be killed."""
import subprocess
from threading import Thread
from native import SPEECH

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def voices():
    result = subprocess.run([SPEECH, "--voices"], capture_output=True, timeout=6,
                            creationflags=HIDDEN)
    return result.stdout.decode().splitlines() if not result.returncode else []


def play(text, options, cancel, started):
    voice, rate, volume = options
    args = [SPEECH, "--notify", "--rate", str(rate), "--volume", str(volume)]
    if voice:
        args.extend(["--voice-name", voice])
    if cancel.is_set():
        return
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=HIDDEN) as child:
        def watch():
            if child.stdout.readline().strip() == b"playing" and not cancel.is_set():
                started()

        reader = Thread(target=watch, daemon=True)
        reader.start()
        try:
            if not cancel.is_set():
                child.stdin.write(text[:4096].encode("utf-8"))
            child.stdin.close()
            while child.poll() is None:
                if cancel.wait(.02):
                    child.kill()
                    break
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(2)
            reader.join(1)
        if child.returncode and not cancel.is_set():
            raise RuntimeError("朗读失败，请检查系统中文语音包和输出设备。")
