"""Windows entry point for the CoreS3 desktop companion."""
import argparse
from collections import deque
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from companion import Companion
from conversation import Conversation
from dialogue import Memory, Models
from hearing import CloudHearing, list_microphones
from local_chat import LOCAL, RULES, FILE
from local_memory import open_memory
from native import ROOT, Native
from observations import Vision
from pc_panel import PcPanel
from pc_events import SCENES
from shared import SharedService, RobotAdapter, InkAdapter
from shared_panel import SharedPanel
from voice_io import voices

BG, PAPER, INK, SOFT = "#eaf2f2", "#ffffff", "#153943", "#4c686f"
TEAL, DEEP = "#00776e", "#07534f"
FONT = ("Microsoft YaHei UI", -14)
STATES = dict(awake="醒着", sleeping="睡眠", listening="聆听", thinking="思考",
              speaking="说话", happy="开心", error="没听清")
MODES = {"正常": "normal", "安静": "quiet", "免打扰": "dnd"}


def style(root):
    ui = ttk.Style(root)
    ui.theme_use("clam")
    ui.configure(".", background=PAPER, foreground=INK, font=FONT, borderwidth=0)
    ui.configure("TButton", width=-4, background="#e5f1ef", padding=(9, 7), anchor="center")
    ui.map("TButton", background=[("pressed", "#b9dcd7"), ("active", "#cde6e1")])
    ui.configure("Accent.TButton", background=TEAL, foreground="white")
    ui.map("Accent.TButton", background=[("active", DEEP)])
    ui.configure("TNotebook", background=BG, tabmargins=0)
    ui.configure("TNotebook.Tab", padding=(13, 10), background=BG, foreground=SOFT)
    ui.map("TNotebook.Tab", padding=[("selected",(13,10))], expand=[("selected",(0,0,0,0))], background=[("selected", PAPER)], foreground=[("selected", DEEP)])
    ui.configure("TEntry", fieldbackground="#eff5f5", padding=7)
    ui.configure("TCombobox", padding=5)
    ui.map("TCombobox", fieldbackground=[("readonly", "#eff5f5")])
    ui.configure("TCheckbutton", padding=3)
    ui.map("TCheckbutton", background=[("active", "#eef6f5")])
    ui.configure("Horizontal.TProgressbar", background=TEAL, troughcolor=BG)
    ui.configure("Treeview", rowheight=26, fieldbackground=PAPER)
    ui.configure("Treeview.Heading", background=BG)
    root.option_add("*TCombobox*Listbox.font", FONT)


def row(parent, pady=4):
    frame = ttk.Frame(parent)
    frame.pack(fill="x", pady=pady)
    return frame


def label(parent, text, **kw):
    obj = ttk.Label(parent, text=text, **kw)
    obj.pack(side="left", padx=(0, 7))
    return obj


def note(parent, text, width=510):
    obj = ttk.Label(parent, text=text, foreground=SOFT, wraplength=width, justify="left")
    obj.pack(fill="x", pady=5)
    return obj


def button(parent, title, command, primary=False, end=False):
    obj = ttk.Button(parent, text=title, command=command,
                     style="Accent.TButton" if primary else "TButton")
    obj.pack(side="right" if end else "left", padx=(0, 6))
    return obj


def check(parent, title, command, init=False):
    value = tk.BooleanVar(parent, init)
    ttk.Checkbutton(parent, text=title, variable=value,
                    command=lambda: command(value.get())).pack(side="left", padx=(0, 7))
    return value


def select(parent, values, width, command=None):
    obj = ttk.Combobox(parent, values=list(values), width=width, state="readonly")
    obj.current(0)
    obj.pack(side="left", padx=(0, 6))
    if command:
        obj.bind("<<ComboboxSelected>>", lambda e: command(obj.get()))
    return obj


def number(parent, low, high, value, width=4):
    obj = ttk.Spinbox(parent, from_=low, to=high, width=width)
    obj.set(str(value))
    obj.pack(side="left", padx=(0, 7))
    return obj


class Studio:
    def __init__(self, root, data, models=None, cloud=None, timeouts=(12, 30, 120), memory_path=None):
        self.root, self.data, self.timeouts = root, data, timeouts
        root.title("Nivea Robot   ·   CoreS3 桌面模拟器")
        root.configure(bg=BG)
        root.minsize(962, 610)
        style(root)
        data.mkdir(parents=True, exist_ok=True)
        self.native = Native(timeouts)
        self.memory = Memory(memory_path or data/"robot.sqlite")
        self.service = SharedService(data/"shared.sqlite")
        self.robot, self.ink = RobotAdapter(self.service), InkAdapter(self.service)
        self.talk = Conversation(self.native, self.memory, self.log, models, cloud)
        self.companion = Companion(self.talk, self.robot, self.refresh)
        self.vision = Vision(self.native, self.companion.report)
        self.talk.intent = self.companion.intent
        self.talk.observation = self.vision.recent
        self.talk.on_sleep = lambda: self.vision.stop("已休眠，观察已关闭。")
        self.edges = deque(maxlen=24)
        self.edge_at = self.pc_at = 0
        self.ppm = self.callback = None
        self.closed = False
        self._layout()
        self._apply()
        self.talk.recall = self.shared.recall
        self.f2_press = None
        root.bind("<KeyPress-F2>", self._ptt_start)
        root.bind("<KeyRelease-F2>", self._ptt_end)
        root.bind("<FocusOut>", self._focus_out)
        root.bind("<Escape>", lambda e: self.stop())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.log("提示", "可以直接打字。试试在视觉页点「示例照片」，再问“你看到了什么？”")
        self.entry.focus_set()
        self.tick()

    def _layout(self):
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=22, pady=(17, 12))
        tk.Label(header, text="Nivea", font=(FONT[0], -26, "bold"), fg=DEEP, bg=BG).pack(side="left")
        tk.Label(header, text="  /  桌面机器人", font=(FONT[0], -17), fg=SOFT, bg=BG).pack(side="left")
        self.indicator = tk.Label(header, text="", font=FONT, fg=DEEP, bg=BG)
        self.indicator.pack(side="right")
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=20, pady=(0, 16))
        left = ttk.Frame(body, padding=16)
        left.pack(side="left", fill="y", padx=(0, 14))
        self.face = tk.Canvas(left, width=320, height=240, bg="#12383d", highlightthickness=0)
        self.face.pack()
        self.face_image = self.face.create_image(0, 0, anchor="nw")
        self.face.bind("<ButtonPress-1>", self._down)
        self.face.bind("<ButtonRelease-1>", lambda e: self.edges.append("up"))
        top = row(left, 8)
        self.state = label(top, "", foreground=DEEP, font=(FONT[0], -18, "bold"))
        self.phase = ttk.Label(top, foreground=SOFT)
        self.phase.pack(side="right")
        self.status = note(left, "", 314)
        self.level = ttk.Progressbar(left, maximum=100)
        self.level.pack(fill="x", pady=5)
        actions = row(left, 6)
        self.mic = button(actions, "说话  F2", self.talk.mic, True)
        button(actions, "停止  Esc", self.stop)
        self.mute = button(actions, "静音", self._mute)
        self.sleep = button(actions, "休眠", self._sleep)
        note(left, "轻触互动，双击收音或打断，长按休眠。\nEsc 停止声音、唤醒监听和视觉采集。", 310)
        self.tabs = ttk.Notebook(body, width=572, height=460)
        self.tabs.pack(side="left", fill="both", expand=True)
        self.chat_page = self._page("对话")
        self._chat()
        self._sound(self._page("语音"))
        self._eyes(self._page("视觉"))
        self.pc = PcPanel(self.tabs, self._pc_event)
        self.tabs.add(self.pc, text="电脑")
        self.shared = SharedPanel(self.tabs, self.service, self.robot, self.ink, self.talk)
        self.tabs.add(self.shared, text="共享")
        self._settings(self._page("行为与设置"))
        self.tabs.bind("<<NotebookTabChanged>>", lambda e: self.refresh())
        self.footer = tk.Label(self.root, anchor="w", bg="#dcebea", fg=SOFT, font=FONT, padx=20, pady=8)
        self.footer.pack(side="bottom", fill="x")

    def _page(self, title):
        obj = ttk.Frame(self.tabs, padding=15)
        self.tabs.add(obj, text=title)
        return obj

    def _chat(self):
        parent = self.chat_page
        top = row(parent)
        label(top, "对话引擎")
        self.model = select(top, self._model_names(), 24, self._model)
        self.model.set(self.talk.model)
        button(top, "配置接口", self._providers, end=True)
        opts = row(parent)
        check(opts, "保存对话到本机", lambda v: setattr(self.talk, "save_history", v))
        check(opts, "允许创建共享待办", lambda v: setattr(self.companion, "grant_tasks", v))
        self.share_local = check(row(parent, 0), "允许所选模型读取本机偏好和最近对话（含外部接口）",
                                 lambda v: setattr(self.talk, "share_local", v))
        self.chat = tk.Text(parent, font=FONT, bg="#f2f7f7", fg=INK, relief="flat", wrap="char",
                            padx=12, pady=9, spacing2=3, spacing3=5, height=7, width=45, state="disabled")
        self.chat.tag_configure("妮薇娅", foreground=TEAL, font=(FONT[0], -14, "bold"))
        self.chat.tag_configure("提示", foreground=SOFT)
        self.chat.pack(fill="both", expand=True, pady=6)
        tools = row(parent, 2)
        button(tools, "本地记忆", lambda: open_memory(self.root, self.memory))
        button(tools, "清空本次会话", self._clear)
        button(tools, "问问眼前的画面", lambda: self.talk.text("你看到了什么？"))
        bottom = row(parent)
        self.entry = ttk.Entry(bottom, font=FONT)
        self.entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entry.bind("<Return>", self._send)
        button(bottom, "发送", self._send, True)
        note(parent, "可说或输入“添加待办 复习今天的课程”。本地记忆与共享库分别管理。")

    def _sound(self, parent):
        top = row(parent)
        label(top, "输入设备")
        self.devices = [(None, "系统默认麦克风")]
        self.device = select(top, [self.devices[0][1]], 26, self._device)
        button(top, "刷新设备", self._devices)
        opts = row(parent)
        label(opts, "中文识别")
        self.asr = select(opts, ["本地 SenseVoice"] + (["云端识别"] if self.talk.cloud else []),
                          18, self._asr)
        button(opts, "选择 WAV", self._wav)
        self.cloud_note = note(parent, "轻按 F2 自动断句，长按 F2 松开结束。单轮最多 8 秒。")
        modes = row(parent)
        check(modes, "连续对话", lambda v: setattr(self.talk, "continuous", v))
        self.wake = check(modes, "开启本机唤醒监听", self.talk.arm)
        note(parent, "说“你好妮薇娅”，停顿，等聆听提示后再说问题。唤醒使用本地识别。连续对话在朗读结束后重新收音，没听清就停。")
        ttk.Separator(parent).pack(fill="x", pady=10)
        opts = row(parent)
        self.read = check(opts, "朗读回答", self._read, True)
        self.voices = [""]
        try:
            self.voices += voices()
        except Exception:
            self._read(False)
            self.read.set(False)
        self.voice = select(opts, ["系统中文音色"] + self.voices[1:], 32, self._voice)
        sliders = row(parent, 7)
        label(sliders, "语速")
        self.rate = number(sliders, -10, 10, 0)
        label(sliders, "音量")
        self.volume = number(sliders, 0, 100, 75)
        button(sliders, "应用音色和音量", self._voice)
        self.sound_info = note(parent, "语速 −10 至 10，音量 0 至 100。朗读和麦克风互斥。")
        button(row(parent), "生成示例并转写（不播放）", self._sample)

    def _eyes(self, parent):
        top = row(parent)
        label(top, "摄像头编号")
        self.camera = number(top, 0, 99, 0)
        button(top, "观察一次", lambda: self._see("once"))
        button(top, "开启实时观察", lambda: self._see("live"), True)
        button(top, "关闭", self.vision.stop)
        self.preview = check(row(parent), "显示带框画面预览（仅本窗口）", self._preview, True)
        tools = row(parent)
        self.example = select(tools, ["咖啡杯", "宇航员", "猫"], 8)
        button(tools, "示例照片", self._example)
        button(tools, "打开图片", self._photo)
        button(tools, "合成测试", lambda: self._see("test", "circle"))
        self.scene_info = note(parent, "未开启。")
        self.picture = tk.Canvas(parent, height=152, width=250, bg="#eaf2f2", highlightthickness=0)
        self.picture.pack(pady=5)
        self.thumb = self.picture.create_image(125, 76, anchor="center")
        self.placeholder = self.picture.create_text(125, 76, text="暂无预览", fill=SOFT, font=FONT)
        button(row(parent), "询问画面内容", lambda: self._ask_eyes("你看到了什么？"))
        note(parent, "一次观察限 10 秒取图，结果可询问 15 秒。实时观察持续至关闭或休眠。仅本地识别，不保存画面，不识别身份。")

    def _settings(self, parent):
        top = row(parent)
        label(top, "主动反馈")
        self.mode = select(top, MODES, 7)
        label(top, "注视间隔 / 秒")
        self.interval = number(top, 1, 30, 3)
        label(top, "冷却 / 秒")
        self.cooldown = number(top, 5, 3600, 45, 5)
        button(top, "应用", self._apply)
        note(parent, "安静模式收敛自主动作和主动语音。免打扰还会关闭电脑提示和主动问候。两种模式均保留手动交互。")
        check(row(parent), "允许实时画面首次有人出现时语音问候（每天一次）",
              lambda v: setattr(self.companion, "greet_voice", v))
        check(row(parent), "共享电脑事件（含任务名、Git 分支与摘要、专注记录）",
              lambda v: setattr(self.companion, "share_events", v))
        ttk.Separator(parent).pack(fill="x", pady=10)
        label(row(parent), "环境模拟", font=(FONT[0], -16, "bold"))
        tools = row(parent)
        for title, cmd in [("亮光", "light 80"), ("昏暗", "light 5"), ("响声", "sound 90"),
                           ("靠近", "presence 1"), ("离开", "presence 0")]:
            button(tools, title, lambda line=cmd: self.native.command(line))
        tools = row(parent)
        for title, cmd in [("左倾", "tilt -28"), ("摆正", "tilt 0"), ("右倾", "tilt 28"),
                           ("好奇", "react curious"), ("疑惑", "react puzzled")]:
            button(tools, title, lambda line=cmd: self.native.command(line))
        note(parent, "时钟跟随本机。CoreS3 固件共用当前绘制器与行为内核。此处的环境按钮只向模拟器发送事件。")
        self.settings_status = note(parent, "已连接 Windows 模拟器。")
        button(row(parent), "重连模拟器", self.reconnect)

    def _apply(self):
        try:
            self.companion.settings(MODES[self.mode.get()], int(self.interval.get()), int(self.cooldown.get()))
            self.settings_status.configure(text="已应用。设置在本次运行中生效。")
        except ValueError:
            self.settings_status.configure(text="注视间隔请输入 1 至 30，冷却请输入 5 至 3600。")

    def _model_names(self):
        return [RULES] + ([LOCAL] if FILE.is_file() else []) + list(self.talk.remote_names)

    def _model(self, name):
        self.talk.interrupt("已切换对话引擎。")
        self.talk.model = name
        self.share_local.set(False)
        self.talk.share_local = False
        self.refresh()

    def _providers(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("添加对话或识别接口")
        dialog.configure(bg=PAPER)
        body = ttk.Frame(dialog, padding=18)
        body.pack(fill="both", expand=True)
        kind = select(row(body), ["对话模型", "云端语音识别"], 22)
        items = []
        for title in ("完整接口地址", "模型名", "密钥环境变量"):
            line = row(body)
            label(line, title, width=14)
            item = ttk.Entry(line, width=46)
            item.pack(side="left")
            items.append(item)
        note(body, "兼容 Chat Completions 或 multipart audio/transcriptions 的完整 URL。对话模型可用英文逗号分隔。接口仅本次有效。密钥请填写环境变量名。")
        info = note(body, "添加后须手动选择。外部对话接口会收到你的文字，云端识别会收到所选音频。")
        def save():
            url, name, key = [x.get().strip() for x in items]
            try:
                if kind.current() == 0:
                    provider = Models(url, [s.strip() for s in name.split(",")], key or None)
                    self.talk.set_models(provider)
                    self.model.configure(values=self._model_names())
                    self.model.current(0)
                    self._model(RULES)
                else:
                    self.talk.cloud = CloudHearing(url, name, key or None)
                    self.asr.configure(values=("本地 SenseVoice", "云端识别"))
                    self.asr.current(0)
                    self._asr(None)
                dialog.destroy()
            except ValueError as e:
                info.configure(text=str(e))
        button(row(body), "添加并返回", save, True)

    def _device(self, _):
        self.talk.interrupt("已切换输入设备。")
        self.talk.device = self.devices[self.device.current()][0]

    def _devices(self):
        try:
            self.devices = list_microphones()
            self.device.configure(values=[name for _, name in self.devices])
            self.device.current(0)
            self._device(None)
        except Exception as e:
            self.sound_info.configure(text=str(e))

    def _asr(self, _):
        self.talk.interrupt("已切换语音识别引擎。")
        self.talk.use_cloud = self.asr.current() == 1
        self.cloud_note.configure(text="已选外部识别。说话或选择 WAV 时会将本轮音频发到配置的接口。"
                                  if self.talk.use_cloud else "中文识别在本机完成。")

    def _read(self, value):
        self.talk.speak = value
        if not value and self.talk.turn:
            self.talk.interrupt("已关闭朗读。")

    def _voice(self, _=None):
        try:
            rate, volume = int(self.rate.get()), int(self.volume.get())
            if not -10 <= rate <= 10 or not 0 <= volume <= 100:
                raise ValueError()
            self.talk.options = self.voices[self.voice.current()], rate, volume
            self.sound_info.configure(text=f"已应用语速 {rate}，音量 {volume}。")
        except ValueError:
            self.sound_info.configure(text="语速须为 −10 至 10，音量须为 0 至 100。")

    def _wav(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("PCM WAV", "*.wav")])
        if path:
            self.tabs.select(self.chat_page)
            self.talk.wav(path)

    def _sample(self):
        from sample_audio import question_wave
        self.talk.interrupt()
        self.read.set(False)
        self._read(False)
        self.asr.current(0)
        self._asr(None)
        self.model.set(RULES)
        self._model(RULES)
        self.tabs.select(self.chat_page)
        self.log("提示", "静默示例已切到本地识别和离线指令，朗读已关闭。")
        try:
            self.talk.wav(question_wave())
        except Exception:
            self.log("提示", "请检查中文 SAPI 和临时目录。")

    def _preview(self, enabled):
        self.vision.preview = enabled
        if not enabled:
            self.vision.ppm = None

    def _see(self, source, value=None):
        try:
            self.vision.start(source, int(self.camera.get()) if value is None else value, self.preview.get())
        except (ValueError, RuntimeError) as e:
            self.vision.stop(str(e))

    def _example(self):
        path = ("coffee.png", "astronaut.png", "chelsea.png")[self.example.current()]
        self._see("file", ROOT/"tests/samples/vision"/path)

    def _photo(self):
        path = filedialog.askopenfilename(parent=self.root,
                                          filetypes=[("照片", "*.jpg *.jpeg *.png *.webp *.bmp")])
        if path:
            self._see("file", path)

    def _ask_eyes(self, question):
        self.tabs.select(self.chat_page)
        self.talk.text(question)

    def _send(self, event=None):
        text = self.entry.get().strip()
        if text:
            self.entry.delete(0, "end")
            self.talk.text(text)

    def _clear(self):
        self.talk.interrupt("本次会话已清空，持久记忆仍保留。")
        self.talk.history.clear()
        self.talk.nickname = ""
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")

    def _ptt_start(self, event=None):
        if self.f2_press is None:  # Windows key-repeat must not open another turn.
            self.talk.mic()
            self.f2_press = time.monotonic(), self.talk.turn
        return "break"

    def _ptt_end(self, event=None):
        if self.f2_press:
            start, job = self.f2_press
            self.f2_press = None
            if (job and job is self.talk.turn and job.kind == "mic"
                    and time.monotonic() - start >= .45):
                job.finish.set()
        return "break"

    def _focus_out(self, event):
        if self.f2_press and self.root.focus_displayof() is None:
            _, job = self.f2_press
            self.f2_press = None
            if job and job is self.talk.turn and job.kind == "mic":
                self.talk.interrupt("窗口已失去焦点，停止按键收音。")

    def _down(self, event):
        if self.native.command("info")["state"] == "awake":
            x = min(100, max(-100, round(event.x * 200/319 - 100)))
            y = min(100, max(-100, round(event.y * 200/239 - 100)))
            self.native.command(f"look {x} {y}")
        self.edges.append("down")

    def _pc_event(self, kind, data):
        self.companion.pc(kind, data)

    def log(self, sender, value):
        self.chat.configure(state="normal")
        self.chat.insert("end", sender + "   ", sender)
        self.chat.insert("end", str(value) + "\n")
        if int(self.chat.index("end-1c").split(".")[0]) > 240:
            self.chat.delete("1.0", "41.0")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def refresh(self):
        if self.tabs.select() == str(self.shared):
            self.shared.refresh()

    def _reset_edges(self):
        self.edges.clear()
        self.native.command("reset-touch")

    def _mute(self):
        self._reset_edges()
        self.talk.mute()

    def _sleep(self):
        self._reset_edges()
        self.talk.sleep()

    def stop(self):
        self._reset_edges()
        self.talk.interrupt()
        self.vision.stop()

    def reconnect(self):
        self.stop()
        new = Native(self.timeouts)
        if self.native.command("info")["muted"] == "1":
            new.command("mute")
        self.native.close()
        self.native = self.talk.native = self.vision.native = new
        self.companion.command = new.command
        self.companion.next_hour = 0
        new.command("activity " + self.companion.activity)
        self._apply()
        self.settings_status.configure(text="模拟器已重连。音视频采集已停止，须重新开启。")

    def tick(self):
        if self.closed:
            return
        try:
            now = time.monotonic()
            if self.edges and now >= self.edge_at:
                self.native.command(self.edges.popleft())
                self.edge_at = now + .041
            self.talk.tick()
            info = self.talk.info
            self.vision.tick(info["state"])
            live = self.vision.active and self.vision.active[2] == "live"
            self.companion.tick(live)
            if now >= self.pc_at:
                self.pc.tick()
                self.pc_at = now + .12
            self._draw(info)
        except Exception as exc:
            self.status.configure(text="运行异常 · " + str(exc)[:60])
            if getattr(self, "last_error", None) != str(exc):
                self.last_error = str(exc)
                self.log("提示", self.last_error)
        finally:
            if not self.closed:
                self.callback = self.root.after(33, self.tick)

    def _draw(self, info):
        self.image = tk.PhotoImage(data=self.native.frame(), format="PPM")
        self.face.itemconfigure(self.face_image, image=self.image)
        if self.ppm is not self.vision.ppm:
            self.ppm = self.vision.ppm
            self.photo = tk.PhotoImage(data=self.ppm, format="PPM") if self.ppm else None
            self.picture.itemconfigure(self.thumb, image=self.photo or "")
            self.picture.itemconfigure(self.placeholder, state="hidden" if self.photo else "normal")
        state = info["state"]
        self.state.configure(text=STATES[state])
        self.phase.configure(text="会话 " + info["session"] if info["session"] != "0" else "CoreS3  ·  320 × 240")
        self.status.configure(text=self.talk.status)
        self.scene_info.configure(text=self.vision.status)
        self.mic.configure(text="说完了" if state == "listening" else "说话  F2")
        self.sleep.configure(text="唤醒" if state == "sleeping" else "休眠")
        self.mute.configure(text="解静音" if info["muted"] == "1" else "静音")
        self.wake.set(self.talk.wake)
        job = self.talk.turn or self.talk.watcher
        self.level.configure(value=job.level if job else 0)
        cam = bool(self.vision.active and self.vision.active[2] in ("once", "live"))
        mic = ("唤醒监听中" if self.talk.watcher else "收音中" if state == "listening" and job
               and job.kind == "mic" else "麦克风关")
        self.indicator.configure(text="Windows 模拟器    ·    " + mic + "    ·    摄像头" + ("开" if cam else "关"))
        self.footer.configure(text="    /    ".join((self.talk.model[:42], self.asr.get(),
                              "朗读开" if self.talk.speak and info["muted"] == "0" else "朗读关",
                              "Ink 模拟设备", SCENES[self.companion.activity])))

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.callback:
            self.root.after_cancel(self.callback)
        self.stop()
        self.pc.close()
        self.shared.close()
        self.vision.close()
        self.talk.close()
        self.memory.close()
        self.service.close()
        self.native.close()
        self.root.destroy()


def main():
    p = argparse.ArgumentParser(description="Nivea Robot")
    p.add_argument("--data", type=Path, default=ROOT/"data")
    p.add_argument("--memory", type=Path)
    p.add_argument("--endpoint")
    p.add_argument("--model", action="append")
    p.add_argument("--key-env")
    p.add_argument("--asr-endpoint")
    p.add_argument("--asr-model")
    p.add_argument("--asr-key-env")
    p.add_argument("--timeouts", nargs=3, type=int, default=(12, 30, 120))
    args = p.parse_args()
    root = tk.Tk()
    root.withdraw()
    try:
        models = Models(args.endpoint, args.model, args.key_env) if args.endpoint else None
        cloud = (CloudHearing(args.asr_endpoint, args.asr_model or "", args.asr_key_env)
                 if args.asr_endpoint else None)
        Studio(root, args.data, models, cloud, args.timeouts, args.memory)
    except Exception as exc:
        messagebox.showerror("无法启动 Nivea Robot", str(exc), parent=root)
        root.destroy()
        raise
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()
