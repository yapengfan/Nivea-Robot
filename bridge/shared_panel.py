"""User-controlled shared data, model permissions and simulated Ink in Tk."""

from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from shared import Conflict, KINDS


TITLES = dict(preference="称呼与偏好", memory="对话记忆", calendar="日程", todo="待办",
              study="学习计划", focus="专注记录", work="工作状态", project="项目状态",
              device="设备状态", event="交互事件")
STATUS = {"open": "待办", "doing": "进行中", "done": "已完成"}
ERRORS = (ValueError, OSError, sqlite3.Error, RecursionError)


def _short(value, length=48):
    value = " ".join(str(value).split())
    return value[:length] + ("…" if len(value) > length else "")


class SharedPanel(ttk.Frame):
    def __init__(self, parent, service, robot, ink, conversation):
        super().__init__(parent, padding=6)
        self.service, self.robot, self.ink = service, robot, ink
        self.conversation = conversation
        self.dialog = None
        self.entries, self.today = {}, []
        self.online = True

        def row():
            frame = ttk.Frame(self)
            frame.pack(fill="x", pady=2)
            return frame

        def button(frame, label, command):
            b = ttk.Button(frame, text=label, width=-4, command=command)
            b.pack(side="left", padx=2)
            return b

        top = row()
        self.filter = ttk.Combobox(top, values=["全部共享", *TITLES.values()],
                                   state="readonly", width=10)
        self.filter.current(0)
        self.filter.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        self.filter.pack(side="left", padx=2)
        button(top, "新增", self._edit)
        button(top, "查看编辑", self._selected)
        button(top, "删除", self._delete)
        button(top, "导入", self._import)
        button(top, "导出", self._export)

        grid = ttk.Frame(self)
        grid.pack(fill="both", expand=True, pady=3)
        self.tree = ttk.Treeview(grid, show="headings", selectmode="browse",
                                 columns=("kind", "text", "status", "version"), height=4)
        for key, heading, size in (("kind", "分类", 82), ("text", "共享内容", 148),
                                   ("status", "状态", 62), ("version", "版本", 50)):
            self.tree.heading(key, text=heading)
            self.tree.column(key, width=size, minwidth=36, stretch=(key == "text"))
        self.tree.bind("<Double-Button-1>", lambda _: self._selected())
        scroll = ttk.Scrollbar(grid, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        sharing = row()
        button(sharing, "选择对话", lambda: self._choose("memory"))
        button(sharing, "选择偏好", lambda: self._choose("preference"))
        button(sharing, "模型权限", self._access)
        self.permission = ttk.Label(sharing, width=1)
        self.permission.pack(side="left", fill="x", expand=True, padx=4)

        actions = row()
        self.info = ttk.Label(actions, width=1)
        self.info.pack(side="left", fill="x", expand=True)
        self.connect = button(actions, "模拟离线", self._toggle)
        button(actions, "切换完成", self._complete)
        button(actions, "发布日历", self._publish)
        ink_area = row()
        self.display = tk.Listbox(ink_area, height=3, exportselection=False, activestyle="none",
                                  highlightthickness=0, relief="flat", bg="#eff5f5", fg="#153943",
                                  selectbackground="#00776e", selectforeground="white",
                                  font=("Microsoft YaHei UI", -14))
        ink_scroll = ttk.Scrollbar(ink_area, command=self.display.yview)
        ink_scroll.pack(side="right", fill="y")
        self.display.configure(yscrollcommand=ink_scroll.set)
        self.display.pack(fill="x", expand=True)
        ttk.Label(self, text="Ink 仅模拟今日列表。发布日历只写本机文件，不发送至实物。").pack(anchor="w")
        self.refresh()

    def recall(self, model):
        return self.service.context(KINDS, limit=8, model=model) if model else ""

    def refresh(self):
        try:
            selection = self.tree.selection()
            index = self.filter.current()
            records = self.robot.items(list(TITLES)[index - 1] if index > 0 else None)
            self.entries = {e["id"]: e for e in records}
            self.tree.delete(*self.tree.get_children())
            for item in records:
                self.tree.insert("", "end", iid=item["id"], values=(
                    TITLES[item["kind"]], _short(item["text"]),
                    STATUS.get(item["status"], item["status"]), item["version"]))
            if selection and selection[0] in self.entries:
                self.tree.selection_set(selection[0])
                self.tree.see(selection[0])

            chosen = self.display.curselection()
            current = self.today[chosen[0]]["id"] if chosen and self.today else None
            self.today = self.ink.today()
            self.display.delete(0, tk.END)
            for i, item in enumerate(self.today):
                self.display.insert(tk.END, item["title"])
                if item["id"] == current:
                    self.display.selection_set(i)
                    self.display.see(i)
            if not self.today:
                self.display.insert(tk.END, "今日暂无待办、日程或学习计划")
            model = self.conversation.model
            n = len(self.service.policies().get(model, []))
            self.permission.configure(text=f"当前模型可读 {n} 类" if n else "当前模型未授权")
            self.online = next(d["online"] for d in self.service.devices()
                               if d["device"] == self.ink.device)
            self.connect.configure(text="模拟离线" if self.online else "恢复同步")
            title = "模拟在线" if self.online else f"离线 · 待同步 {len(self.ink.pending())}"
            self.info.configure(text=f"Ink 今日 · {title}")
        except ERRORS as exc:
            self.info.configure(text=f"读取失败：{exc}")

    def _window(self, title):
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.destroy()
        top = self.dialog = tk.Toplevel(self)
        top.title(title)
        top.transient(self.winfo_toplevel())
        top.columnconfigure(0, weight=1)
        top.grab_set()
        return top

    def _save(self, action, dialog=None):
        try:
            action()
        except ERRORS as exc:
            messagebox.showerror("未能保存", str(exc), parent=dialog or self)
            self.refresh()
            return
        if dialog:
            dialog.destroy()
        self.refresh()

    def _item(self):
        chosen = self.tree.selection()
        if not chosen:
            messagebox.showinfo("共享数据", "请先选中一条共享记录。", parent=self)
            return None
        return self.entries.get(chosen[0])

    def _selected(self):
        item = self._item()
        if item:
            self._edit(item)

    def _choose(self, kind):
        try:
            if kind == "memory":
                choices = [f"用户：{q}\n机器人：{a}" for q, a in reversed(self.conversation.history)]
            else:
                prefs = self.conversation.memory.preferences()
                choices = [f"{k}={v}" for k, v in prefs.items()]
        except ERRORS as exc:
            return messagebox.showerror("读取失败", str(exc), parent=self)
        if not choices:
            return messagebox.showinfo("选择共享内容", "目前没有可选内容。", parent=self)
        self._edit(kind=kind, choices=choices)

    def _edit(self, item=None, kind=None, choices=None):
        top = self._window("编辑共享记录" if item else "新增共享记录")
        fields = ttk.Frame(top, padding=12)
        fields.grid(sticky="nsew")
        fields.columnconfigure(1, weight=1)
        ttk.Label(fields, text="分类").grid(row=0, column=0, sticky="w")
        category = ttk.Combobox(fields, values=list(TITLES.values()), state="readonly")
        category.grid(row=0, column=1, sticky="ew")
        index = self.filter.current()
        default = list(TITLES)[index - 1] if index > 0 else "todo"
        category.current(list(TITLES).index(item["kind"] if item else kind or default))
        if item or kind:
            category.configure(state="disabled")
        body = tk.Text(fields, width=52, height=8, wrap="word", undo=True)
        if choices:
            chooser = ttk.Combobox(fields, state="readonly", values=[
                f"{i + 1}. {_short(s, 40)}" for i, s in enumerate(choices)])
            chooser.grid(row=1, columnspan=2, sticky="ew", pady=6)
            chooser.current(0)

            def choose(_):
                body.delete("1.0", "end")
                body.insert("1.0", choices[chooser.current()])
            chooser.bind("<<ComboboxSelected>>", choose)
            choose(None)
        if item:
            body.insert("1.0", item["text"])
            ttk.Label(fields, text=f"{item['device']} · v{item['version']} · {item['updated_at']}").grid(
                row=1, columnspan=2, sticky="w")
        body.grid(row=2, columnspan=2, sticky="ew", pady=6)
        ttk.Label(fields, text="状态").grid(row=3, column=0, sticky="w")
        status = ttk.Combobox(fields, values=list(STATUS.values()))
        status.grid(row=3, column=1, sticky="ew")
        if item:
            status.set(STATUS.get(item["status"], item["status"]))
        ttk.Label(fields, text="日期").grid(row=4, column=0, sticky="w")
        day = ttk.Entry(fields)
        day.grid(row=4, column=1, sticky="ew", pady=6)
        if item:
            day.insert(0, item["day"])
        ttk.Label(fields, text="日期用 YYYY-MM-DD。留空的待办、学习计划和日程每天显示。\n"
                  "保存后两端共享，已授权此分类的模型也可以读取。").grid(
                      row=5, columnspan=2, sticky="w")

        def save():
            key = list(TITLES)[category.current()]
            text = body.get("1.0", "end-1c")
            state = {v: k for k, v in STATUS.items()}.get(status.get(), status.get())
            if item:
                self.robot.update(item["id"], item["version"], text, state, day=day.get().strip())
            else:
                self.robot.create(key, text, status=state, day=day.get().strip())
                self.filter.current(0)

        ttk.Button(fields, text="保存到共享库", command=lambda: self._save(save, top)).grid(
            row=6, columnspan=2, sticky="e", pady=6)

    def _delete(self):
        item = self._item()
        if item and messagebox.askyesno("删除共享记录",
               "确认删除两端共享的这条记录？离线端将在同步后移除。\n" + _short(item["text"]),
               parent=self):
            self._save(lambda: self.robot.delete(item["id"], item["version"]))

    def _access(self):
        policies = self.service.policies()
        names = list(dict.fromkeys(m for m in [self.conversation.model, *policies] if m))
        if not names:
            return messagebox.showinfo("模型权限", "请先选择一个模型。", parent=self)
        top = self._window("模型读取权限")
        combo = ttk.Combobox(top, values=names, width=58, state="readonly")
        combo.grid(row=0, columnspan=2, padx=12, pady=10, sticky="ew")
        combo.current(0)
        ttk.Label(top, text="允许下一次及以后的对话读取所选分类中最近 8 条共享记录。\n"
                  "使用远程模型时，内容会随请求发送。清空并保存可撤销权限。\n"
                  "不会在此授权设备本地记忆或当前会话。").grid(
                      row=1, columnspan=2, padx=12, pady=6, sticky="w")
        selected = {key: tk.BooleanVar(top) for key in TITLES}
        for i, (key, var) in enumerate(selected.items()):
            ttk.Checkbutton(top, text=TITLES[key], variable=var).grid(
                row=2 + i // 2, column=i % 2, padx=12, pady=3, sticky="w")

        def load(_=None):
            for key, var in selected.items():
                var.set(key in policies.get(combo.get(), []))
        combo.bind("<<ComboboxSelected>>", load)
        load()

        def save():
            allowed = [key for key, var in selected.items() if var.get()]
            self._save(lambda: self.service.set_policy(combo.get(), allowed), top)

        ttk.Button(top, text="全部取消", command=lambda: [v.set(False) for v in selected.values()]).grid(
            row=8, column=0, padx=12, pady=12, sticky="w")
        ttk.Button(top, text="保存权限", command=save).grid(row=8, column=1, padx=12, sticky="e")

    def _complete(self):
        selected = self.display.curselection()
        if not selected or not self.today:
            return messagebox.showinfo("Ink 模拟", "先选中一条今日记录。", parent=self)
        item = self.today[selected[0]]
        self._save(lambda: self.ink.update(item["id"], item["version"], item["text"],
                                           "open" if item["status"] == "done" else "done"))

    def _toggle(self):
        def change():
            while True:
                try:
                    self.ink.set_online(not self.online)
                    return
                except Conflict as exc:
                    remote = self.service.current(exc.item_id)
                    local = next((r for r in reversed(self.ink.pending()) if r["id"] == exc.item_id), None)
                    if not remote or not local:
                        raise

                    def summary(row):
                        return "已删除" if row["deleted"] else _short(row["text"]) + " " + row["status"]

                    notice = f"共享库：{summary(remote)}\n离线修改：{summary(local)}\n"
                    if remote["deleted"]:
                        if not messagebox.askyesno("同步冲突", notice + "放弃离线修改并继续？", parent=self):
                            return
                        answer = True
                    else:
                        answer = messagebox.askyesnocancel("同步冲突",
                            notice + "是：保留共享库版本。否：采用离线修改。取消：保持离线。", parent=self)
                        if answer is None:
                            return
                    self.ink.resolve(exc.item_id, "remote" if answer else "local", remote["version"])
        self._save(change)

    def _export(self):
        path = filedialog.asksaveasfilename(parent=self, title="导出全部共享记录为新的明文文件",
                                            defaultextension=".json", confirmoverwrite=False)
        if path:
            self._save(lambda: self.service.export_file(path))

    def _import(self):
        path = filedialog.askopenfilename(parent=self, title="导入共享记录", filetypes=[("JSON", "*.json")])
        if path and messagebox.askyesno("导入共享记录",
                "导入文件内所有共享记录？已有模型权限也会适用于这些新内容。\n"
                "遇到同编号不同内容时，本批不会导入。", parent=self):
            self._save(lambda: self.service.import_file(path))

    def _publish(self):
        root = filedialog.askdirectory(parent=self, title="选择专用空目录或上次发布目录")
        if not root or not messagebox.askyesno("发布到本地",
                "将待办、日程、学习计划和状态写入共享日历及 Ink 快照。\n"
                "若旧 Bridge 已配置读取此目录，它可以同步这些内容。\n" + root, parent=self):
            return

        def publish():
            self.ink.publish(root)
            messagebox.showinfo("已发布本地文件", f"日历文件\n{Path(root) / 'shared.ics'}\n"
                                "日程变更后请重新发布，或使用持续发布模式。", parent=self)
        self._save(publish)

    def close(self):
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.destroy()
