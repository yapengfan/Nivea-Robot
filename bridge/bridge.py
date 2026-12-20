"""Nivea Robot text bridge. Run this file directly with Python 3.10+."""

import argparse
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path
import re
import sqlite3
import sys
import time

from channel import LinkError, Simulator
from dialogue import Memory, Models, offline_reply
from playback import narrate
from serial_link import SerialLink
from scene import observe


DEFAULT_SIMULATOR = Path(__file__).resolve().parents[1] / "build" / "robot-simulator.exe"
DEVICE = re.compile(
    r"(?:info|pose|hardware|touch|sleep|wake|mute|unmute|advance [0-9]{1,10}|hour [0-9]{1,2}"
    r"|activity (?:idle|work|study|game)|presence [01]|vision (?:on|off)|tilt -?[0-9]{1,2}"
    r"|(?:sound|light|progress) [0-9]{1,3}|(?:look|object) -?[0-9]{1,3} -?[0-9]{1,3})"
)
HELP = """直接输入文字。离线可试「上一句」或「我的偏好」。
/remember 键=值   /forget 键   /memory   /history   /clear   /model [名称]
/info   /pose   /hardware   /touch   /sleep   /wake   /mute   /unmute   /advance 毫秒
/hour 0..23   /hour time   /progress 0..100   /tilt -45..45
/activity idle|work|study|game   /presence 0|1   /sound 0..100   /light 0..100
/look X Y   /vision on|off   /object X Y   坐标为 -100..100 的整数
/scene circle|square   仅分析本地合成测试图
/help   /reconnect   /quit"""


def turn(robot, memory, models, question, *, voice=False, realtime=False):
    if not 1 <= len(question) <= 2048:
        raise ValueError("每次请输入 1 至 2048 个字符。")
    # The user can already have started listening by double-tapping the face.
    info = robot.command("info") if realtime else ""
    if not info.startswith("state=listening "):
        robot.command("listen")
        info = robot.command("info")
    session = re.search(r"\bsession=([1-9][0-9]{0,9})\b", info)
    if not info.startswith("state=listening ") or not session:
        raise ValueError("当前没有聆听会话，请重新开始。")
    number = session.group(1)
    try:
        robot.command(f"think {number}")
        reply = models.reply(question, memory) if models else offline_reply(question, memory)
        if realtime and not models:
            time.sleep(0.45)  # Keep an instant offline response visible.
        robot.command(f"speak {number}")
        print("Nivea>", reply, flush=True)
        if voice:
            narrate(robot, number, reply)
        elif realtime:
            time.sleep(0.9)
        robot.command(f"voice-done {number}")
    except BaseException:
        # Never interrupt a new session or mask the original error.
        with suppress(LinkError, ValueError):
            robot.command(f"voice-error {number}")
        raise
    memory.record(question, reply)


def handle(line, robot, memory, models, *, voice=False, realtime=False):
    if not line.startswith("/"):
        turn(robot, memory, models, line, voice=voice, realtime=realtime)
        return
    command, _, arg = line.partition(" ")
    arg = arg.strip()
    if line == "/help":
        print(HELP)
    elif command == "/remember":
        memory.remember(arg)
        print("已记录偏好。")
    elif command == "/forget" and arg:
        memory.forget(arg)
        print("已移除该偏好。")
    elif line == "/memory":
        print(memory.preferences() or "还没有偏好。")
    elif line == "/history":
        turns = memory.recent()
        if not turns:
            print("没有可用的历史。")
        for question, answer in turns:
            print(f"你> {question}\nNivea> {answer}")
    elif line == "/clear":
        memory.clear()
        print("已清空当前记忆库的全部偏好和对话。")
    elif command == "/model":
        if not models:
            print("当前为离线回显，未配置模型。")
        else:
            if arg:
                models.select(arg)
            print("当前模型", models.name, "可选", ", ".join(models.names))
    elif line == "/hour time":
        print(robot.command(f"hour {datetime.now().hour}"))
    elif command == "/scene":
        observe(robot, arg)
    elif realtime and line.startswith("/advance "):
        raise ValueError("当前设备使用实时时钟，无需手动推进。")
    elif DEVICE.fullmatch(line[1:]):
        print(robot.command(line[1:]))
    else:
        raise ValueError("无法识别该命令。输入 /help 查看格式。")


def chat(robot, memory, models, **options):
    print(HELP)
    while True:
        try:
            line = input("你> ").strip()
        except EOFError:
            return
        if line == "/quit":
            return
        if line == "/reconnect":
            return "reconnect"
        if line:
            try:
                handle(line, robot, memory, models, **options)
            except ValueError as error:
                print("提示", error)
            except LinkError as error:
                print("连接已断开，本轮不会重发。", error)
                try:
                    return "reconnect" if input("输入 /reconnect 重连，其他输入退出。").strip() == "/reconnect" else None
                except EOFError:
                    return


def main():
    parser = argparse.ArgumentParser(description="Nivea Robot 电脑文字桥接")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="内存中的离线演示")
    mode.add_argument("--chat", action="store_true", help="交互输入")
    backend = parser.add_mutually_exclusive_group()
    backend.add_argument("--simulator", type=Path, default=DEFAULT_SIMULATOR)
    backend.add_argument("--preview", action="store_true", help="在实时表情窗口中运行")
    backend.add_argument("--port", help="连接指定的本地串口，如 COM5，需要 pyserial")
    parser.add_argument("--voice", action="store_true", help="用本机 Windows 语音朗读回复")
    parser.add_argument("--trace", action="store_true", help="显示模拟器协议")
    parser.add_argument("--memory", type=Path, help="可选的本机 SQLite 路径")
    parser.add_argument("--history", type=int, choices=range(9), default=4)
    parser.add_argument("--endpoint", help="完整 Chat Completions URL")
    parser.add_argument("--model", action="append", help="模型名，可重复指定")
    parser.add_argument("--key-env", help="存放访问密钥的环境变量名")
    parser.add_argument("--share-memory", action="store_true", help="允许发送偏好和所选历史")
    args = parser.parse_args()
    if not args.endpoint and (args.model or args.key_env or args.share_memory):
        parser.error("模型选项需要 --endpoint。")
    if args.demo and (args.endpoint or args.memory or args.port is not None):
        parser.error("--demo 仅用于本地模拟，持久记忆、串口和模型请使用 --chat。")
    try:
        models = (Models(args.endpoint, args.model, args.key_env, args.share_memory)
                  if args.endpoint else None)
        if models:
            print(f"文字发送至 {models.url.hostname}，当前模型 {models.name}。")
            print("包含偏好及所选历史。" if args.share_memory else "只发送当前输入。")
        else:
            print("离线文字回显，无模型、录音、摄像和电脑活动采集。")
        print("本地记忆", args.memory or "仅限本次运行")
        argv = ([str(DEFAULT_SIMULATOR.with_name("robot-preview.exe")), "--bridge"]
                if args.preview else [str(args.simulator.resolve())])
        if args.voice:
            print("已开启 Windows 本机朗读。")
        options = dict(voice=args.voice, realtime=args.preview or args.port is not None)
        device = (SerialLink(args.port, trace=args.trace) if args.port is not None
                  else Simulator(argv, trace=args.trace or args.demo))
        with closing(Memory(args.memory or ":memory:", args.history)) as memory:
            while True:
                with device as robot:
                    if args.preview:
                        print("已连接实时表情窗口，可双击表情取消本轮对话。")
                    if args.port is not None:
                        print("已连接串口", args.port)
                    if args.demo:
                        for line in ("/activity study", "/presence 1", "/remember 称呼=小方块",
                                     "你好", "上一句", "/info", "/vision on", "/scene circle"):
                            print("你>", line)
                            handle(line, robot, memory, None, **options)
                        break
                    if chat(robot, memory, models, **options) != "reconnect":
                        break
    except KeyboardInterrupt:
        return 130
    except (LinkError, OSError, ValueError, sqlite3.Error) as error:
        print("桥接已停止。", error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    sys.exit(main())
