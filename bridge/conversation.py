"""Own all session transitions and SQLite access on the GUI thread."""
from dataclasses import dataclass, field
from queue import SimpleQueue, Empty
from threading import Event, Thread, Lock
from copy import copy
import datetime
import re
import time

from dialogue import offline_reply
import hearing
import observations
from local_chat import Local, LOCAL, RULES, FILE
from voice_io import play


@dataclass
class Turn:
    session: str
    kind: str
    cancel: Event = field(default_factory=Event)
    finish: Event = field(default_factory=Event)
    visual: object = None
    question: str = ""
    level: int = 0


@dataclass
class Snapshot:
    prefs: dict
    turns: list

    def preferences(self):
        return self.prefs

    def recent(self):
        return self.turns


class Conversation:
    def __init__(self, native, memory, log, models=None, cloud=None, clock=time.monotonic):
        self.native, self.memory, self.log = native, memory, log
        self.clock, self.models, self.cloud = clock, models, cloud
        self.remote_names = {}
        self.set_models(models)
        self.hearing, self.play, self.local = hearing.Hearing(), play, Local()
        self.events = SimpleQueue()
        self.audio = Lock()
        self.audio_thread = None
        self.turn = self.watcher = self.again = None
        self.wake = self.continuous = self.use_cloud = False
        self.device = None
        self.model = LOCAL if FILE.exists() else RULES
        self.options = ("", 0, 75)
        self.speak = True
        self.share_local = self.save_history = False
        self.recall = lambda name: ""
        self.intent = lambda question: None
        self.history = []
        self.nickname = ""
        self.status = "可直接输入文字，或按 F2 开始说话。"
        self.info = native.command("info")
        self.earliest = 0
        self.observation = lambda: None
        self.on_sleep = lambda: None
        self.sleeping = False

    def set_models(self, models):
        self.models = models
        self.remote_names = {}
        if models:
            for name in models.names:
                key = f"{name} @ {models.url.scheme}://{models.url.netloc}{models.url.path}"
                self.remote_names[key] = name

    def _run(self, job, target, audio=False):
        def run():
            try:
                if audio:
                    with self.audio:
                        if not job.cancel.is_set():
                            target()
                elif not job.cancel.is_set():
                    target()
            except Exception as e:
                message = str(e) if isinstance(e, (ValueError, RuntimeError)) else "处理失败，请检查本机组件和设备。"
                self.events.put((job, "error", message[:220]))
        thread = Thread(target=run, daemon=True)
        if audio:
            self.audio_thread = thread
        thread.start()

    def _stop_watcher(self):
        if self.watcher:
            self.watcher.cancel.set()
            self.watcher = None

    def arm(self, enabled):
        self.wake = enabled
        if not enabled:
            self._stop_watcher()
            self.status = "已关闭唤醒监听。"
        elif self.native.command("info")["muted"] == "1":
            self.wake = False
            self.status = "请先解除静音。"
        elif self.info["state"] == "sleeping":
            self.native.command("wake")

    def _watch(self):
        job = self.watcher = Turn("0", "wake")
        device = self.device
        self.status = "本地唤醒监听中 · 请说“你好妮薇娅”"
        def listen():
            ok = hearing.wait_for_wake_word(device, job.cancel, lambda n: setattr(job, "level", n),
                                            lambda s: None, hearing=self.hearing)
            if ok:
                self.events.put((job, "wake", None))
        self._run(job, listen, True)

    def _drop(self):
        if self.turn:
            self.turn.cancel.set()
            if self.turn.kind in ("mic", "notice") or self.info["state"] == "speaking":
                self.earliest = self.clock() + .55
        self.again = self.turn = None

    def interrupt(self, reason="已打断。", disarm=True):
        self._stop_watcher()
        if disarm:
            self.wake = False
        self._drop()
        info = self.native.command("info")
        if info["session"] != "0":
            self.native.command("cancel " + info["session"])
        self.info = self.native.command("info")
        self.status = reason

    def mute(self):
        muted = self.native.command("info")["muted"] == "1"
        self.interrupt("已解除静音。" if muted else "已静音，仍可打字。")
        self.native.command("unmute" if muted else "mute")
        self.info = self.native.command("info")

    def sleep(self):
        if self.native.command("info")["state"] == "sleeping":
            self.native.command("wake")
            self.status = "已唤醒。"
        else:
            self.interrupt("已休眠。")
            self.native.command("sleep")
        self.tick()

    def close(self):
        self.interrupt()
        if self.audio_thread:
            self.audio_thread.join(1.5)

    def _new(self, kind, command):
        self.interrupt(disarm=False)
        if not self.native.command(command):
            self.status = "当前无法收音，请检查静音设置。"
            return
        self.info = self.native.command("info")
        self.turn = Turn(self.info["session"], kind)
        return self.turn

    def text(self, question):
        question = question.strip()
        if not 0 < len(question) <= 2000:
            self.status = "请输入 1 至 2000 字。"
            return
        if job := self._new("typed", "text"):
            self._ask(job, question)

    def announce(self, text):
        if self.turn or self.info["state"] != "awake" or self.info["muted"] == "1":
            return
        if job := self._new("notice", "text"):
            self._answer(job, text)

    def mic(self):
        if self.turn and self.turn.kind == "mic" and self.info["state"] == "listening":
            self.turn.finish.set()
            self.status = "正在结束收音…"
            return
        if job := self._new("mic", "listen"):
            self._capture(job)

    def wav(self, path):
        if job := self._new("wav", "listen"):
            self._capture(job, path)

    def _capture(self, job, path=None):
        self.status = "正在准备识别…" if path else "正在准备麦克风…"
        self._stop_watcher()
        engine = self.cloud if self.use_cloud and self.cloud else self.hearing
        device = self.device

        def stage(name):
            self.events.put((job, name, None))

        def capture():
            if path:
                stage("recognizing")
                text = engine.transcribe_wav(path, job.cancel)
            else:
                if job.cancel.wait(max(0, self.earliest - self.clock())):
                    return
                text = engine.listen(device, job.cancel, job.finish,
                                     lambda n: setattr(job, "level", n), stage)
            self.events.put((job, "question", text))
        self._run(job, capture, True)

    def _ask(self, job, question):
        if not question.strip():
            return self._error(job, "没听清楚，请重试。")
        job.question = question.strip()
        self.log({"typed": "你", "wav": "音频", "mic": "识别"}[job.kind], job.question)
        self.status = "正在思考…"
        try:
            answer = self.intent(job.question)
            clean = re.sub(r"[\s，。！、？?!]", "", job.question)
            name = re.match(r"^(?:你好[，,。]?)?(?:我叫|请叫我|以后叫我)([\w·]{1,16})(?:[，,。！!\s]|$)", job.question)
            if name and not name[1].startswith(("什么", "啥")):
                self.nickname = name[1]
            if answer is None and re.fullmatch(r"(?:你还记得|你知道|刚才说)?我叫(?:什么(?:名字)?|啥)(?:吗)?", clean):
                known = self.nickname or self.memory.preferences().get("称呼")
                answer = f"你叫{known}。" if known else "你还没告诉我该怎么称呼你。"
            prompt = job.question
            if answer is None and re.search(r"(?:介绍|解释).*(?:看到|看见|画面|图里|眼前)|(?:看到的|画面中|这个东西).*(?:用途|怎么用|做什么)", clean):
                obs = self.observation()
                if self.model == LOCAL and obs and obs.target:
                    job.visual = obs
                    # The model only explains the category. It is not a source
                    # of facts about this particular scene or its contents.
                    noun = obs.target["name"]
                    prompt = (f"请给“{noun}”写一条通用的中文词典释义，说明一般用途或类别。"
                              f"以“{noun}通常”或“{noun}是”开头，只写一句，不要举例。")
                else:
                    answer = observations.describe(obs, clean)
            elif answer is None and observations.is_question(clean):
                answer = observations.describe(self.observation(), clean)
            if answer is None and clean in ("我的偏好", "上一句", "我上一句说了什么"):
                if clean != "我的偏好" and self.history:
                    answer = "你上一句说的是「" + self.history[-1][0] + "」。"
                else:
                    answer = offline_reply("上一句" if clean != "我的偏好" else clean, self.memory)
            if answer is None and re.fullmatch(r"(现在)?(几点了?|什么时间)", clean):
                answer = "现在是" + datetime.datetime.now().strftime("%H点%M分。")
            if answer is None and self.model == RULES:
                if clean.startswith(("你好", "早安", "早上好", "晚上好", "嗨")):
                    answer = self.memory.preferences().get("称呼", "朋友") + "，你好。我在这里。"
                else:
                    answer = "我现在能帮你记待办、读出时间、回顾上一句，或介绍刚才看过的画面。"
            if answer is not None:
                self.events.put((job, "answer", answer))
                return
            model = self.model
            snapshot = Snapshot({}, [])
            if not job.visual:
                if self.share_local:
                    snapshot.prefs.update(self.memory.preferences())
                    snapshot.turns = list(self.history) or self.memory.recent()
                elif model == LOCAL:
                    snapshot.turns = list(self.history)
                shared = self.recall(model)
                if shared:
                    snapshot.prefs["用户选择共享的资料"] = shared
            remote = copy(self.models)
            if model != LOCAL:
                remote.select(self.remote_names[model])
                remote.share_memory = bool(snapshot.prefs or snapshot.turns)

            def resolve():
                reply = (self.local.reply(prompt, snapshot, job.cancel)
                         if model == LOCAL else remote.reply(job.question, snapshot))
                self.events.put((job, "answer", reply))
            self._run(job, resolve)
        except Exception as e:
            self._error(job, str(e))

    def _answer(self, job, answer):
        if job.visual:
            now = self.observation()
            if (not now or not now.target or now.grant is not job.visual.grant or
                    now.source != job.visual.source or
                    now.target["label"] != job.visual.target["label"] or
                    (now.source != "live" and now is not job.visual)):
                answer = "之前的画面已失效，请重新观察。"
            else:
                noun = now.target["name"]
                extra = answer.split("。")[0].strip()
                general = (extra.startswith((noun + "通常", noun + "是", noun + "一般"))
                           and not re.search(r"图中|照片|画面|看到|这[只个张里]|镜头", extra))
                answer = observations.describe(now, "看到了什么")
                if general:
                    answer += extra + "。"
        if job.question:
            self.log("妮薇娅", answer)
            self.history = (self.history + [(job.question, answer)])[-8:]
            if self.save_history:
                try:
                    self.memory.record(job.question, answer)
                except Exception:
                    self.log("提示", "本轮未能写入本地记忆。")
        if not self.speak or self.info["muted"] == "1" or not self.options[2]:
            self._done(job)
            return
        self.status = "正在准备朗读…"
        options = self.options

        def playback():
            self.play(answer, options, job.cancel, lambda: self.events.put((job, "playing", None)))
            self.events.put((job, "done", None))
        self._run(job, playback, True)

    def _done(self, job):
        ok = self.native.command("voice-done " + job.session)
        self._drop()
        self.status = "本轮结束。"
        if ok and job.kind == "mic" and self.continuous:
            self.again = self.clock() + .65
            self.status = "即将继续聆听 · Esc 停止"

    def _error(self, job, message):
        if job is self.watcher:
            self.arm(False)
        else:
            self.native.command("voice-error " + job.session)
            self._drop()
        self.status = message
        self.log("提示", message)

    def _sync(self):
        self.info = info = self.native.command("info")
        sleeping = info["state"] == "sleeping"
        if sleeping and not self.sleeping:
            self._drop()
            self._stop_watcher()
            self.wake = False
            self.on_sleep()
            self.status = "休眠中 · 长按或按唤醒键。"
        self.sleeping = sleeping
        if self.turn and self.turn.session != info["session"]:
            self._drop()
            self.status = "已打断。" if info["fault"] == "none" else "会话超时，已停止本轮处理。"
            self.log("提示", self.status)
        if info["muted"] == "1":
            self.wake = False
            self._stop_watcher()
        if not self.turn and info["state"] == "listening":
            self.turn = Turn(info["session"], "mic")
            self._capture(self.turn)

    def tick(self):
        self._sync()
        for _ in range(32):
            try:
                job, event, value = self.events.get_nowait()
            except Empty:
                break
            self._sync()
            if job.cancel.is_set() or (job is not self.turn and job is not self.watcher):
                continue
            if event == "error":
                self._error(job, value)
            elif event == "wake":
                self.mic()
            elif event == "recording":
                self.status = "正在收音 · 停顿后自动结束"
            elif event == "recognizing":
                job.level = 0
                self.native.command("think " + job.session)
                self.status = "正在识别中文…"
            elif event == "question":
                if self.info["state"] == "listening":
                    self.native.command("think " + job.session)
                self._ask(job, value)
            elif event == "answer":
                self._answer(job, value)
            elif event == "playing":
                self.native.command("speak " + job.session)
                self.status = "正在朗读 · Esc 打断"
            elif event == "done":
                self._done(job)
        self._sync()
        if self.watcher and self.watcher.level >= 70:
            self.native.command("sound " + str(min(100, self.watcher.level)))
        if not self.turn and self.info["state"] == "awake" and self.info["muted"] == "0":
            if self.again is not None:
                if not self.continuous:
                    self.again = None
                elif self.clock() >= self.again:
                    self.mic()
            elif self.wake and not self.watcher and self.clock() >= self.earliest:
                self._watch()
