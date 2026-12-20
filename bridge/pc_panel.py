"""Embeddable PC panel. All widget and event operations stay on the Tk thread."""

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from pc_events import Events, Poller, Scope, SCENES, STATUSES, exe_names


def _duration(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    return f"{minutes:02}:{seconds:02}"


def _number(text, low, high, name):
    if not text.isdecimal() or len(text) > 4 or not low <= int(text) <= high:
        raise ValueError(f"{name}须为 {low} 至 {high} 的整数。")
    return int(text)


class PcPanel(ttk.Frame):
    def __init__(self, parent, on_event):
        super().__init__(parent, padding=8)
        self.events = Events(on_event)
        self.poller = Poller()
        self.dialog = None
        self.closed = False
        self._lines = {}

        def row():
            frame = ttk.Frame(self)
            frame.pack(fill="x", pady=3)
            return frame

        def label(name):
            self._lines[name] = tk.StringVar(self)
            ttk.Label(self, textvariable=self._lines[name], width=1).pack(fill="x", pady=3)

        top = row()
        self.heading = tk.StringVar(self)
        ttk.Label(top, textvariable=self.heading).pack(side="left")
        ttk.Button(top, text="全部关闭", command=self.disable, width=9).pack(side="right")
        ttk.Button(top, text="采集与联动设置", command=self._settings).pack(side="right", padx=5)

        scene = row()
        self.modes = [None, *SCENES]
        self.scene = ttk.Combobox(scene, values=["按设置", *SCENES.values()], state="readonly", width=8)
        self.scene.current(0)
        self.scene.pack(side="left")
        ttk.Button(scene, text="切换场景", width=9, command=self._choose).pack(side="left", padx=5)
        self.stats = tk.StringVar(self)
        ttk.Label(scene, textvariable=self.stats).pack(side="right")

        timer = row()
        self.timer = ttk.Combobox(timer, values=("学习", "工作", "休息"), state="readonly", width=6)
        self.timer.current(0)
        self.timer.pack(side="left")
        self.minutes = ttk.Spinbox(timer, from_=1, to=240, width=4)
        self.minutes.set("25")
        self.minutes.pack(side="left", padx=(6, 2))
        ttk.Label(timer, text="分钟").pack(side="left")
        ttk.Button(timer, text="开始", width=6, command=self._start).pack(side="left", padx=5)
        ttk.Button(timer, text="取消", width=6, command=self._stop).pack(side="left")
        self.remaining = tk.StringVar(self)
        ttk.Label(timer, textvariable=self.remaining).pack(side="right")

        task = row()
        ttk.Label(task, text="任务进度").pack(side="left")
        self.percent = ttk.Spinbox(task, from_=0, to=100, width=4)
        self.percent.pack(side="left", padx=(6, 2))
        ttk.Label(task, text="%").pack(side="left")
        ttk.Button(task, text="提交", width=6, command=self._submit).pack(side="left", padx=5)
        self.bar = ttk.Progressbar(task, length=72)
        self.bar.pack(side="left", fill="x", expand=True, padx=5)
        self.value = tk.StringVar(self, value="未提交")
        ttk.Label(task, textvariable=self.value).pack(side="right")

        ttk.Separator(self).pack(fill="x", pady=7)
        for name in ("activity", "git", "task", "feedback", "notice"):
            label(name)
        self._refresh()

    def _choose(self):
        self.events.choose(self.modes[self.scene.current()])
        self.events.notice = "已切换场景，原有计时已停止。"
        self._refresh()

    def _start(self):
        try:
            minutes = _number(self.minutes.get(), 1, 240, "分钟数")
            self.events.start(("study", "work", "rest")[self.timer.current()], minutes)
        except ValueError as exc:
            self.events.notice = str(exc)
        self._refresh()

    def _stop(self):
        self.events.stop()
        self._refresh()

    def _submit(self):
        try:
            percent = _number(self.percent.get(), 0, 100, "进度")
            self.events.submit(percent)
            self.bar["value"] = percent
            self.value.set(f"{percent}%")
        except ValueError as exc:
            self.events.notice = str(exc)
        self._refresh()

    def _settings(self):
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.lift()
            return
        dlg = self.dialog = tk.Toplevel(self)
        dlg.title("电脑联动设置")
        dlg.transient(self.winfo_toplevel())
        form = ttk.Frame(dlg, padding=14)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)
        cfg = self.events.scope
        fields = {}

        def select(entry, folder):
            if folder:
                path = filedialog.askdirectory(parent=dlg, title="选择 Git 工作区根目录")
            else:
                path = filedialog.askopenfilename(parent=dlg, filetypes=[("任务快照", "*.json")])
            if path:
                entry.delete(0, "end")
                entry.insert(0, path)

        def field(row, key, title, value, placeholder=""):
            enabled = tk.BooleanVar(form, bool(value))
            fields[key] = enabled, tk.StringVar(form, value or placeholder)
            ttk.Checkbutton(form, text=title, variable=enabled).grid(row=row, column=0, sticky="w")
            entry = ttk.Entry(form, textvariable=fields[key][1], width=36)
            entry.grid(row=row, column=1, sticky="ew", padx=8, pady=4)
            if key in ("repo", "tool_file"):
                ttk.Button(form, text="选择", width=6, command=lambda: select(entry, key == "repo")
                           ).grid(row=row, column=2)

        ttk.Label(form, text="勾选后才采集。进程名用逗号分隔，例如 Code.exe, devenv.exe。"
                  ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        field(1, "work", "工作前台", ", ".join(cfg.work))
        field(2, "study", "学习前台", ", ".join(cfg.study))
        field(3, "games", "运行中的游戏", ", ".join(cfg.games))
        field(4, "idle", "空闲阈值（分）", cfg.idle_seconds // 60, "5")
        field(5, "breaks", "休息提醒（分）", cfg.break_seconds // 60, "45")
        field(6, "repo", "Git 项目", cfg.repo)
        field(7, "tool_file", "开发任务 JSON", cfg.tool_file)
        permissions = ttk.Frame(form)
        permissions.grid(row=8, column=0, columnspan=3, sticky="w", pady=8)
        settings = {}
        for key, title in (("stats", "学习统计"), ("scenes", "同步场景"),
                           ("feedback", "自动反馈"), ("voice", "允许播报")):
            settings[key] = tk.BooleanVar(form, getattr(cfg, key))
            ttk.Checkbutton(permissions, text=title, variable=settings[key]).pack(side="left", padx=4)
        ttk.Label(form, text="设置仅本次有效。工具只读指定快照，不读取窗口标题、屏幕或按键内容。"
                  ).grid(row=9, columnspan=3, sticky="w")
        warning = tk.StringVar(form)
        ttk.Label(form, textvariable=warning, foreground="#b44436").grid(row=10, columnspan=3, sticky="w")

        def apply():
            options = {k: v.get() for k, v in settings.items()}
            try:
                for key, (checked, value) in fields.items():
                    if not checked.get():
                        continue
                    text = value.get().strip()
                    if key in ("work", "study", "games"):
                        options[key] = exe_names(text)
                    elif key in ("idle", "breaks"):
                        options["idle_seconds" if key == "idle" else "break_seconds"] = (
                            _number(text, 1, 240, "分钟数") * 60)
                    else:
                        path = Path(text)
                        if not path.is_absolute() or path.drive.startswith("\\\\"):
                            raise ValueError("请选择本地绝对路径。")
                        if key == "tool_file" and path.suffix.lower() != ".json":
                            raise ValueError("请选择 JSON 格式的任务快照。")
                        options[key] = str(path)
                updated = Scope(**options)
                if set(updated.work) & set(updated.study):
                    raise ValueError("同一前台程序不能同时分配给工作和学习。")
            except ValueError as exc:
                warning.set(str(exc))
                return
            self.poller.configure(updated)
            self.events.configure(updated)
            dlg.destroy()
            self._refresh()

        ttk.Button(form, text="应用设置", command=apply).grid(row=11, column=1, sticky="e")
        ttk.Button(form, text="取消", command=dlg.destroy, width=6).grid(row=11, column=2)

    def _refresh(self):
        e = self.events
        cfg, data = e.scope, e.data
        self.heading.set("电脑采集中" if cfg.samples() else "电脑采集已关")
        self.stats.set("学习累计 " + _duration(e.study) if cfg.stats else "学习统计已关")
        self.remaining.set(_duration(e.deadline - e.last + .99) if e.timer else "未计时")
        status = [f"当前场景　{SCENES.get(e.scene, '未指定')}"]
        if data.get("foreground"):
            status.append(data["foreground"][:18])
        if data.get("games"):
            status.append("游戏 " + sorted(data["games"])[0][:18])
        if data.get("idle") is not None:
            status.append(f"空闲 {data['idle']} 秒")
        self._lines["activity"].set(" · ".join(status))
        self._lines["git"].set("Git　" + (data.get("git") or ("等待读取" if cfg.repo else "已关")))
        task = data.get("task")
        summary = "等待读取" if cfg.tool_file else "已关"
        if task:
            tool, name, state, percent = task
            summary = f"{tool[:12]} · {name[:18]} · {STATUSES[state]}"
            if percent is not None:
                summary += f" {percent}%"
        self._lines["task"].set("开发任务　" + summary)
        self._lines["feedback"].set("　".join(name + ("开" if value else "关") for name, value in
                                            (("同步场景", cfg.scenes), ("自动反馈", cfg.feedback),
                                             ("允许播报", cfg.voice))))
        sources = {"foreground": "前台", "games": "游戏", "idle": "空闲", "git": "Git", "task": "任务"}
        self._lines["notice"].set("读取失败，请检查设置　" + "、".join(sources[k] for k in sorted(e.errors))
                                  if e.errors else e.notice)

    def tick(self):
        if self.closed:
            return
        update = self.poller.poll()
        if update:
            self.events.receive(*update)
        else:
            self.events.tick()
        self._refresh()

    def disable(self):
        if self.events.scene:
            self.events.callback("activity", {"mode": "idle", "source": "manual", "text": "联动已关闭"})
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.destroy()
        self.events = Events(self.events.callback)
        self.poller.configure(self.events.scope)
        self.scene.current(0)
        self.percent.set("")
        self.value.set("未提交")
        self.bar["value"] = 0
        self._refresh()

    def close(self):
        self.closed = True
        self.poller.close()
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.destroy()
