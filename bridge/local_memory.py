"""Review and edit only the two SQLite tables owned by dialogue.Memory."""

import json
from pathlib import Path
import sqlite3
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText


FORMAT = "nivea.local-memory"
MAX_BYTES = 512 * 1024


def turns(memory):
    return list(memory.db.execute("SELECT id, question, answer FROM nivea_turns ORDER BY id"))


def snapshot(memory):
    return {"type": FORMAT, "schemaVersion": 1, "preferences": memory.preferences(),
            "turns": [{"question": q, "answer": a} for _, q, a in turns(memory)]}


def _text(value, limit, label, multiline=False):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit or
            any((ord(c) < 32 and (not multiline or c not in "\n\r\t"))
                or 0xd800 <= ord(c) <= 0xdfff for c in value)):
        raise ValueError(f"{label}须为 1 至 {limit} 个有效字符。")


def _pref(key, value):
    _text(key, 32, "偏好名")
    _text(value, 128, "偏好值")
    if "=" in key or key != key.strip():
        raise ValueError("偏好名不能包含等号或首尾空格。")


def _turn(question, answer):
    _text(question, 4096, "问题", True)
    _text(answer, 8192, "回答", True)


def validate(data):
    if (not isinstance(data, dict) or set(data) != {"type", "schemaVersion", "preferences", "turns"}
            or data["type"] != FORMAT or type(data["schemaVersion"]) is not int
            or data["schemaVersion"] != 1):
        raise ValueError("文件不是受支持的本地记忆备份。")
    prefs, rows = data["preferences"], data["turns"]
    if not isinstance(prefs, dict) or len(prefs) > 16 or not isinstance(rows, list) or len(rows) > 8:
        raise ValueError("备份最多包含 16 条偏好和 8 轮对话。")
    for name, value in prefs.items():
        _pref(name, value)
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"question", "answer"}:
            raise ValueError("备份中的对话字段不完整或有多余字段。")
        _turn(row["question"], row["answer"])
    return data


def _local_json(path):
    path = Path(path)
    if path.suffix.lower() != ".json" or path.drive.startswith("\\\\"):
        raise ValueError("请选择本地 JSON 文件。")
    return path


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("备份中存在重复字段或重名偏好。")
    return result


def read_backup(path):
    with _local_json(path).open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("备份不能超过 512 KiB。")
    try:
        return validate(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("请使用 UTF-8 格式的有效 JSON 备份。") from exc


def export_backup(memory, path, *, overwrite=False):
    path = _local_json(path)
    data = json.dumps(validate(snapshot(memory)), ensure_ascii=False, indent=2).encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("备份超过大小上限。")
    if not overwrite:
        with path.open("xb") as handle:
            handle.write(data)
        return
    db_path = memory.db.execute("PRAGMA database_list").fetchone()[2]
    if db_path and Path(db_path).resolve() == path.resolve():
        raise ValueError("不能用备份覆盖正在使用的数据库。")
    staging = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            staging = Path(handle.name)
            handle.write(data)
        staging.replace(path)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


def restore(memory, data, *, expected):
    validate(data)
    if not data["preferences"] and not data["turns"]:
        raise ValueError("空备份不能覆盖已有记忆。")
    with memory.db as db:
        db.execute("BEGIN IMMEDIATE")
        if snapshot(memory) != expected:
            raise ValueError("确认期间记忆已更新，请刷新后重试。")
        db.execute("DELETE FROM nivea_prefs")
        db.execute("DELETE FROM nivea_turns")
        db.executemany("INSERT INTO nivea_prefs(name, value) VALUES (?, ?)",
                       data["preferences"].items())
        db.executemany("INSERT INTO nivea_turns(question, answer) VALUES (:question, :answer)",
                       data["turns"])


def change_pref(memory, original, replacement):
    """Each pair is (key, value). A missing original adds, a missing replacement removes."""
    if replacement is not None:
        _pref(*replacement)
    with memory.db as db:
        db.execute("BEGIN IMMEDIATE")
        if original is not None:
            deleted = db.execute("DELETE FROM nivea_prefs WHERE name=? AND value=?", original)
            if not deleted.rowcount:
                raise ValueError("该偏好已变化，请刷新后重试。")
        if replacement is not None:
            values = memory.preferences()
            if replacement[0] in values:
                raise ValueError("已有同名偏好，请选择原记录修改。")
            if len(values) >= 16:
                raise ValueError("最多保存 16 条偏好。")
            db.execute("INSERT INTO nivea_prefs(name, value) VALUES (?, ?)", replacement)


def change_turn(memory, original, replacement):
    with memory.db as db:
        if replacement is None:
            changed = db.execute("DELETE FROM nivea_turns WHERE id=? AND question=? AND answer=?",
                                 original)
        else:
            _turn(*replacement)
            changed = db.execute("UPDATE nivea_turns SET question=?, answer=? "
                                 "WHERE id=? AND question=? AND answer=?", (*replacement, *original))
        if not changed.rowcount:
            raise ValueError("对话记录已变化，请刷新后重试。")


class _Editor(tk.Toplevel):
    def __init__(self, parent, memory):
        super().__init__(parent)
        self.memory = memory
        self.title("本地记忆")
        self.transient(parent.winfo_toplevel())
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        database = memory.db.execute("PRAGMA database_list").fetchone()[2]
        storage = "本机数据库" if database else "临时记忆，关闭程序后丢弃"
        ttk.Label(body, text=storage + "  ·  此处只管理已保存的内容。导出的 JSON 是明文。"
                  ).pack(anchor="w", pady=(0, 8))
        book = ttk.Notebook(body)
        book.pack(fill="both", expand=True)
        prefs = ttk.Frame(book, padding=10)
        history = ttk.Frame(book, padding=10)
        book.add(prefs, text="称呼与偏好")
        book.add(history, text="已保存的对话")

        self.prefs = self._table(prefs, "偏好名", "偏好值", self._pick_pref)
        self.key, self.value = tk.StringVar(self), tk.StringVar(self)
        for title, var in (("偏好名", self.key), ("偏好值", self.value)):
            row = ttk.Frame(prefs)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text=title, width=8).pack(side="left")
            ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True)
        self._buttons(prefs, [("设置称呼", self._nickname), ("新增偏好", self._blank),
                              ("保存偏好", self._save_pref), ("删除所选", self._delete_pref)])

        self.history = self._table(history, "你", "机器人", self._pick_turn)
        self.question = self._area(history, "问题", 3)
        self.answer = self._area(history, "回答", 5)
        self._buttons(history, [("保存修改", self._save_turn), ("删除所选", self._delete_turn)])
        self.notice = tk.StringVar(self)
        ttk.Label(body, textvariable=self.notice, wraplength=520).pack(anchor="w", pady=(8, 0))
        self._buttons(body, [("刷新", self._refresh), ("导出 JSON", self._export),
                             ("导入 JSON", self._import), ("关闭", self.destroy)])
        self._refresh()

    def _buttons(self, parent, commands):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(8, 0))
        for title, command in commands:
            ttk.Button(row, text=title, command=lambda action=command: self._guard(action)
                       ).pack(side="left", padx=(0, 6))

    def _guard(self, action):
        try:
            action()
        except (OSError, ValueError, sqlite3.Error) as exc:
            messagebox.showerror("未完成操作", str(exc), parent=self)

    @staticmethod
    def _table(parent, key, title, action):
        row = ttk.Frame(parent)
        row.pack(fill="both", expand=True, pady=(0, 6))
        table = ttk.Treeview(row, columns=("name", "value"), height=7, selectmode="browse",
                             show="headings")
        table.heading("name", text=key)
        table.heading("value", text=title)
        table.column("name", width=180)
        table.column("value", width=330)
        scrollbar = ttk.Scrollbar(row, command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        table.pack(side="left", fill="both", expand=True)
        table.bind("<<TreeviewSelect>>", action)
        return table

    @staticmethod
    def _area(parent, title, height):
        ttk.Label(parent, text=title).pack(anchor="w")
        editor = ScrolledText(parent, wrap="char", height=height, width=54, undo=False)
        editor.pack(fill="both", expand=True, pady=(0, 4))
        return editor

    def _refresh(self):
        self.pref_rows = list(self.memory.preferences().items())
        self.turn_rows = turns(self.memory)[::-1]
        for table, rows in ((self.prefs, self.pref_rows), (self.history, self.turn_rows)):
            table.delete(*table.get_children())
            for i, row in enumerate(rows):
                values = [" ".join(text.split())[:52] for text in row[-2:]]
                table.insert("", "end", iid=str(i), values=values)
        self._blank()
        self.original_turn = None
        for editor in (self.question, self.answer):
            editor.delete("1.0", "end")
        self.notice.set(f"偏好 {len(self.pref_rows)}/16  ·  对话 {len(self.turn_rows)}/8  ·  选择一条以查看和修改。")

    def _blank(self):
        self.prefs.selection_remove(*self.prefs.selection())
        self.original_pref = None
        self.key.set("")
        self.value.set("")

    def _nickname(self):
        self._blank()
        self.key.set("称呼")
        for index, row in enumerate(self.pref_rows):
            if row[0] == "称呼":
                self.prefs.selection_set(str(index))
                self.prefs.see(str(index))
                self._pick_pref()
                break

    def _pick_pref(self, event=None):
        selection = self.prefs.selection()
        if selection:
            self.original_pref = self.pref_rows[int(selection[0])]
            self.key.set(self.original_pref[0])
            self.value.set(self.original_pref[1])

    def _pick_turn(self, event=None):
        selection = self.history.selection()
        if selection:
            self.original_turn = self.turn_rows[int(selection[0])]
            for widget, text in zip((self.question, self.answer), self.original_turn[1:]):
                widget.delete("1.0", "end")
                widget.insert("1.0", text)

    def _confirm(self, description):
        return messagebox.askokcancel("确认操作", description, default="cancel", parent=self)

    def _save_pref(self):
        change_pref(self.memory, self.original_pref, (self.key.get().strip(), self.value.get().strip()))
        self._refresh()

    def _save_turn(self):
        if self.original_turn is None:
            raise ValueError("请先选择一轮对话。")
        replacement = tuple(widget.get("1.0", "end-1c") for widget in (self.question, self.answer))
        change_turn(self.memory, self.original_turn, replacement)
        self._refresh()

    def _delete_pref(self):
        if self.original_pref and self._confirm(f"删除偏好「{self.original_pref[0]}」？此操作不可撤销。"):
            change_pref(self.memory, self.original_pref, None)
            self._refresh()

    def _delete_turn(self):
        if self.original_turn and self._confirm("删除选中的一轮对话？此操作不可撤销。"):
            change_turn(self.memory, self.original_turn, None)
            self._refresh()

    def _export(self):
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", confirmoverwrite=False,
                                            initialfile="nivea-local-memory.json", filetypes=[("JSON", "*.json")])
        if not path:
            return
        exists = Path(path).exists()
        if exists and not self._confirm("目标文件已存在，是否用当前偏好和对话的明文备份覆盖？"):
            return
        export_backup(self.memory, path, overwrite=exists)
        self.notice.set("已导出明文 JSON，请妥善保管。")

    def _import(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("JSON", "*.json")])
        if not path:
            return
        incoming = read_backup(path)
        previous = snapshot(self.memory)
        if not incoming["preferences"] and not incoming["turns"]:
            raise ValueError("空备份不能用于覆盖记忆。")
        if not self._confirm(f"将用文件中的 {len(incoming['preferences'])} 条偏好和 "
                             f"{len(incoming['turns'])} 轮对话，替换当前全部 "
                             f"{len(previous['preferences'])} 条偏好和 {len(previous['turns'])} 轮对话。"
                             "\n未导出的原内容将丢失。确认覆盖？"):
            return
        restore(self.memory, incoming, expected=previous)
        self._refresh()
        self.notice.set("本地记忆已从备份恢复。")


def open_memory(parent, memory):
    """Open or focus the editor. The caller keeps ownership of the database."""
    for window in parent.winfo_children():
        if isinstance(window, _Editor) and window.memory is memory:
            window.deiconify()
            window.lift()
            return window
    return _Editor(parent, memory)
