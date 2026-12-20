"""Small, explicit desktop intents. Model output never executes an action."""
import datetime as dt
import re
import time


def clean_text(text):
    return re.sub(r"[\s，,。！!?？：:、]", "", text)


class Companion:
    def __init__(self, talk, robot, update, clock=time.monotonic):
        self.talk, self.robot, self.update = talk, robot, update
        self.command, self.log, self.clock = talk.native.command, talk.log, clock
        self.mode, self.activity = "normal", "idle"
        self.share_events = self.grant_tasks = self.greet_voice = False
        self.cooldown = 45
        self.last = {}
        self.greeted = None
        self.hour = None
        self.next_hour = 0

    def settings(self, mode, interval, cooldown):
        if mode not in ("normal", "quiet", "dnd") or not 1 <= interval <= 30 or not 5 <= cooldown <= 3600:
            raise ValueError("注视间隔 1 至 30 秒，提醒冷却 5 至 3600 秒。")
        self.mode = mode
        self.cooldown = cooldown
        self.command("mode " + mode)
        self.command(f"pace {interval * 1000}")

    def tick(self, live=False):
        now = self.clock()
        if now >= self.next_hour:
            hour = dt.datetime.now().hour
            self.command(f"hour {hour}")
            self.hour = hour
            self.next_hour = now + 30
        # A user-armed stream can remain active until explicit sleep/stop.
        info = self.talk.info
        if (live or self.talk.wake) and info["state"] == "awake" and int(info["remaining_ms"]) < 9000:
            self.command("wake")

    def _ready(self, kind):
        if self.mode == "dnd" or self.talk.turn or self.talk.again is not None:
            return False
        now = self.clock()
        if now - self.last.get(kind, -1e10) < self.cooldown or now - self.last.get("*", -1e10) < 3:
            return False
        if self.command("info")["state"] != "awake":
            if self.mode != "normal" or not self.command("attend"):
                return False
            self.talk.info = self.command("info")
            self.talk.sleeping = False
        self.last[kind] = self.last["*"] = now
        return True

    def _feedback(self, text, voice, happy):
        if voice and self.mode == "normal" and self.talk.speak and self.talk.info["muted"] == "0":
            self.talk.announce(text)
        else:
            self.command("touch" if happy else "react curious")

    def report(self, kind, value):
        if kind != "presence":
            self.log(kind, value)
            return
        self.log("视觉", "有人进入画面。" if value else "画面中已不再检测到人。")
        if not value:
            return
        today = dt.date.today()
        hour = dt.datetime.now().hour
        if (self.greeted != today and 7 <= hour < 22 and self.mode == "normal"
                and self.activity == "idle" and self._ready("greet")):
            self.greeted = today
            text = "早上好。" if hour < 12 else "下午好。" if hour < 18 else "晚上好。"
            self.log("妮薇娅", text)
            self._feedback(text, self.greet_voice, True)

    def pc(self, kind, data):
        text = data.get("text", "")
        if kind == "activity":
            self.activity = data["mode"]
            self.command("activity " + self.activity)
            if not text:
                text = "切换到" + self.activity
            event, category = "activity", "work"
        else:
            event = data["type"]
            category = ("focus" if event in ("break_reminder", "rest_end", "focus_end")
                        else "project" if event in ("task_done", "tool", "progress", "git") else "event")
        if self.share_events and text:
            try:
                detail = data.get("detail")
                self.robot.create(category, f"{detail} · {text}" if detail else text, status=event)
                self.update()
            except Exception:
                self.log("提示", "这条电脑事件未能写入共享服务。")
        if self.mode == "dnd":
            return
        self.log("电脑", text)
        if event not in ("task_done", "game_start", "game_end", "focus_end", "rest_end", "break_reminder"):
            return
        if self._ready(event):
            self._feedback(text, data.get("voice", False), event not in ("game_end", "break_reminder"))

    def intent(self, text):
        phrase = clean_text(text)
        # A deliberate prefix is required. In particular, quoted text and
        # hypothetical requests must never be treated as executable commands.
        task = re.fullmatch(r"(?:请)?(?:帮我)?(?:创建|新建|添加|记一条|增加|记个|加)(?:一条|一个)?(?:共享)?(?:待办|代办)(?:事项)?[\s，,。:：]*(.+)", text.strip().rstrip("。！？!？"))
        if task:
            if not self.grant_tasks:
                return "请先在对话页允许用语音或文字创建共享待办。"
            title = task[1]
            if len(title) > 160:
                return "待办标题请控制在 160 字以内。"
            for item in self.robot.items("todo"):
                if item["text"] == title and item["status"] == "open" and not item["day"]:
                    return f"已经有待办「{title}」了。"
            self.robot.create("todo", title)
            self.update()
            return f"已添加共享待办「{title}」。"
        if phrase in ("我的待办", "我的代办", "有什么待办", "有哪些待办", "查看待办", "读出待办"):
            tasks = [a["text"] for a in self.robot.items("todo") if a["status"] != "done"]
            return "待办有" + "、".join(tasks[:6]) + "。" if tasks else "目前没有未完成的待办。"
        if phrase in ("几点了", "现在几点了", "上一句", "我的偏好"):
            return None
        if phrase in ("你叫什么名字", "你是谁"):
            return "我是妮薇娅，你的桌面机器人。"
        if phrase in ("你能做什么", "你会做什么"):
            return "我能陪你聊天、看你授权的画面、创建共享待办，还能在专注结束时提醒你。"
        return None
