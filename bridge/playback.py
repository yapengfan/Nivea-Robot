"""Optional local output only. Speech receives text through stdin, never a shell."""

from pathlib import Path
import subprocess
import time


SPEECH = Path(__file__).resolve().parents[1] / "build" / "robot-speech.exe"


def still_speaking(robot, session):
    fields = dict(item.split("=", 1) for item in robot.command("info").split())
    return fields.get("state") == "speaking" and fields.get("session") == session


def narrate(robot, session, reply):
    # Keep the entire answer on screen. Long replies get a short spoken preview.
    if len(reply) > 160:
        print("朗读前 160 字，完整内容见上方。")
    data = reply[:160].encode("utf-8")
    try:
        player = subprocess.Popen([str(SPEECH)], stdin=subprocess.PIPE,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except OSError as exc:
        raise ValueError("未找到可用的 Windows 语音程序。") from exc
    with player:
        try:
            deadline = time.monotonic() + 55
            while True:
                try:
                    _, error = player.communicate(data, timeout=0.15)
                    break
                except subprocess.TimeoutExpired:
                    data = None  # Never send the same text twice.
                    if time.monotonic() >= deadline:
                        raise ValueError("语音播放超时。")
                    if not still_speaking(robot, session):
                        raise ValueError("已停止朗读，本轮对话已结束。")
            if player.returncode:
                reason = error.decode("utf-8", "replace").strip()
                raise ValueError(reason or "无法合成语音，请检查本机中文语音包。")
        finally:
            if player.poll() is None:
                player.kill()
                player.communicate()
