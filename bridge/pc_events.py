"""Opt-in Windows signals, task snapshots and a clock-driven activity controller."""

import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading
import time


SCENES = {"work": "工作", "study": "学习", "game": "游戏", "idle": "空闲", "rest": "休息"}
STATUSES = {"started": "已开始", "running": "进行中", "paused": "已暂停",
            "completed": "已完成", "failed": "未成功", "cancelled": "已取消"}


@dataclass(frozen=True)
class Scope:
    work: tuple = ()
    study: tuple = ()
    games: tuple = ()
    idle_seconds: int = 0
    repo: str = ""
    tool_file: str = ""
    break_seconds: int = 0
    stats: bool = False
    scenes: bool = False
    feedback: bool = False
    voice: bool = False

    def samples(self):
        return any((self.work, self.study, self.games, self.idle_seconds, self.repo, self.tool_file))


def exe_names(text):
    names = tuple(dict.fromkeys(x.strip().casefold() for x in re.split("[,，;；]", text) if x.strip()))
    if not names or any(not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]{1,245}\.exe', name) for name in names):
        raise ValueError("请填写进程名，如 Code.exe。多个进程名用逗号分隔。")
    return names


@lru_cache(maxsize=16)
def _api(library, function, result, *parameters):
    call = getattr(ctypes.WinDLL(library, use_last_error=True), function)
    call.restype = result
    call.argtypes = list(parameters)
    return call


def _close(handle):
    _api("kernel32", "CloseHandle", wt.BOOL, wt.HANDLE)(handle)


def _application(pid):
    handle = _api("kernel32", "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)(
        0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wt.DWORD(32768)
        name = ctypes.create_unicode_buffer(size.value)
        query = _api("kernel32", "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD,
                     wt.LPWSTR, ctypes.POINTER(wt.DWORD))
        return os.path.basename(name.value).casefold() if query(handle, 0, name, ctypes.byref(size)) else ""
    finally:
        _close(handle)


def foreground(allowed):
    hwnd = _api("user32", "GetForegroundWindow", wt.HWND)()
    if not hwnd:
        return ""
    pid = wt.DWORD()
    _api("user32", "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))(
        hwnd, ctypes.byref(pid))
    name = _application(pid.value)
    return name if name in allowed else ""


class _Entry(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("pid", wt.DWORD),
                ("heap", ctypes.c_size_t), ("module", wt.DWORD), ("threads", wt.DWORD),
                ("parent", wt.DWORD), ("priority", wt.LONG), ("flags", wt.DWORD),
                ("name", wt.WCHAR * 260)]


def running_games(allowed):
    snapshot = _api("kernel32", "CreateToolhelp32Snapshot", wt.HANDLE, wt.DWORD, wt.DWORD)(2, 0)
    if snapshot == wt.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        first, advance = [_api("kernel32", "Process32" + op + "W", wt.BOOL, wt.HANDLE,
                               ctypes.POINTER(_Entry)) for op in ("First", "Next")]
        entry = _Entry()
        entry.dwSize = ctypes.sizeof(entry)
        found = set()
        valid = first(snapshot, ctypes.byref(entry))
        while valid:
            name = entry.name.casefold()
            if name in allowed:
                found.add(name)
            valid = advance(snapshot, ctypes.byref(entry))
        if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise ctypes.WinError(ctypes.get_last_error())
        return frozenset(found)
    finally:
        _close(snapshot)


class _LastInput(ctypes.Structure):
    _fields_ = [("size", wt.UINT), ("tick", wt.DWORD)]


def idle_seconds():
    info = _LastInput(ctypes.sizeof(_LastInput), 0)
    if not _api("user32", "GetLastInputInfo", wt.BOOL, ctypes.POINTER(_LastInput))(ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    current = _api("kernel32", "GetTickCount", wt.DWORD)()
    return ((current - info.tick) & 0xffffffff) // 1000


def git_summary(repo):
    """Read just the chosen worktree. Never derive completion from change counts."""
    if not (Path(repo) / ".git").exists():
        raise ValueError("请指定包含 .git 的工作区根目录。")
    result = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(repo),
         "status", "--porcelain=v2", "--branch", "-z", "--ignore-submodules=all"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")},
        timeout=4, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError("Git 工作区不可用。")
    records = iter(result.stdout.split(b"\0"))
    branch = revision = ""
    staged = changed = new = conflicts = 0
    for line in records:
        if line.startswith(b"# branch.head "):
            branch = line[14:].decode("utf-8", "replace")[:24]
        elif line.startswith(b"# branch.oid ") and not line.endswith(b"(initial)"):
            revision = " " + line[13:20].decode("ascii", "replace")
        elif line.startswith((b"1 ", b"2 ")):
            staged += line[2:3] != b"."
            changed += line[3:4] != b"."
            if line.startswith(b"2 "):
                next(records, None)  # The rename source is another NUL-terminated field.
        elif line.startswith(b"u "):
            conflicts += 1
        elif line.startswith(b"? "):
            new += 1
    return f"{branch}{revision} · 暂存 {staged} · 修改 {changed} · 新增 {new} · 冲突 {conflicts}"


def read_task(path):
    """A user-selected UTF-8 snapshot is data only, never a command or speech text."""
    with Path(path).open("rb") as stream:
        data = stream.read(4097)
    if len(data) > 4096:
        raise ValueError("任务快照上限为 4096 字节。")
    try:
        item = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError) as exc:
        raise ValueError("任务快照需要有效的 UTF-8 JSON。") from exc
    return _task_fields(item)


def _task_fields(item):
    if not isinstance(item, dict):
        raise ValueError("任务快照需要 JSON 对象。")
    name, tool = item.get("id"), item.get("tool", "本地工具")
    if any(not isinstance(s, str) or not re.fullmatch(r"[\w. -]{1,48}", s) or not s.strip()
           for s in (name, tool)):
        raise ValueError("任务和工具名称应为简短标识。")
    status = item.get("status")
    progress = item.get("progress")
    if not isinstance(status, str) or status not in STATUSES:
        raise ValueError("未知的任务状态。")
    if "progress" in item and (type(progress) is not int or not 0 <= progress <= 100):
        raise ValueError("任务进度必须是 0 到 100 的整数。")
    if status == "completed" and progress not in (None, 100):
        raise ValueError("已完成的任务进度应为 100 或省略。")
    return tool, name, status, progress


def write_task(path, task_id, status, progress=None, tool="本地工具"):
    """Optional local producer. Publish a complete snapshot with an atomic rename."""
    path = Path(path)
    if not path.is_absolute() or path.drive.startswith("\\\\") or path.suffix.lower() != ".json":
        raise ValueError("请输入本地 JSON 文件的绝对路径。")
    record = dict(tool=tool, id=task_id, status=status)
    if progress is not None:
        record["progress"] = progress
    _task_fields(record)
    if path.exists():
        read_task(path)  # Do not overwrite unrelated JSON files.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staging = Path(temp.name)
    try:
        staging.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def sample(scope, include_git=True, enabled=lambda: True):
    values = {}
    errors = []
    sources = [
        ("foreground", scope.work + scope.study, lambda: foreground(scope.work + scope.study)),
        ("games", scope.games, lambda: running_games(scope.games)),
        ("idle", scope.idle_seconds, idle_seconds),
        ("task", scope.tool_file, lambda: read_task(scope.tool_file)),
        ("git", include_git and scope.repo, lambda: git_summary(scope.repo)),
    ]
    for key, active, read in sources:
        if active and enabled():
            try:
                values[key] = read()
            except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
                errors.append(key)
                values[key] = None
    return values, errors


class Poller:
    """One worker and one replacement slot. Discard results from revoked scopes."""

    def __init__(self):
        self.scope = Scope()
        self.mail = queue.Queue(1)
        self.signal = threading.Event()
        self.worker = None

    def configure(self, scope):
        self.scope = scope
        self.signal.set()
        if scope and scope.samples() and self.worker is None:
            self.worker = threading.Thread(target=self._run, name="NiveaPC", daemon=True)
            self.worker.start()

    def _run(self):
        last = None
        next_git = 0
        while True:
            self.signal.clear()
            scope = self.scope
            if scope is None:
                return
            if not scope.samples():
                self.signal.wait()
                continue
            due = scope is not last or time.monotonic() >= next_git
            values, errors = sample(scope, due, lambda: self.scope is scope)
            if due:
                next_git = time.monotonic() + 15
            last = scope
            if self.scope is scope:
                try:
                    self.mail.get_nowait()
                except queue.Empty:
                    pass
                self.mail.put_nowait((scope, values, errors))
            self.signal.wait(2)

    def poll(self):
        try:
            scope, values, errors = self.mail.get_nowait()
        except queue.Empty:
            return None
        return (values, errors) if self.scope is scope else None

    def close(self):
        self.configure(None)


class Events:
    """All state transitions and callbacks run on the caller's UI thread."""

    def __init__(self, on_event, clock=time.monotonic):
        self.callback, self.clock = on_event, clock
        self.scope = Scope()
        self.scene = self.manual = self.timer = None
        self.minutes = self.deadline = self.active = self.study = 0
        self.last = clock()
        self.data = {}
        self.errors = set()
        self.notice = "尚未开启自动采集与联动"
        self.progress = None

    def configure(self, scope):
        self.tick()
        self.data.clear()
        self.errors.clear()
        unlink = self.scope.scenes and not scope.scenes
        self.scope = scope
        self.active = 0
        if not scope.stats:
            self.study = 0
        self.notice = "设置已应用"
        self._select()
        if unlink:
            self.callback("activity", {"mode": self.manual or "idle", "source": "manual",
                                       "text": "自动场景同步已关闭"})

    def _event(self, kind, text, source, progress=None, explicit=False, detail=None):
        self.notice = text
        if self.scope.feedback or explicit:
            event = dict(type=kind, source=source, text=text, voice=self.scope.voice)
            if detail:
                event["detail"] = detail
            if progress is not None:
                event["progress"] = progress
            self.callback("pc", event)

    def _select(self, explicit=False):
        cfg, data = self.scope, self.data
        app = data.get("foreground")
        if self.timer:
            mode, source = self.timer, "focus"
        elif self.manual:
            mode, source = self.manual, "manual"
        elif data.get("games"):
            mode, source = "game", "game"
        elif cfg.idle_seconds and (data.get("idle") or 0) >= cfg.idle_seconds:
            mode, source = "idle", "idle"
        elif app in cfg.work:
            mode, source = "work", "foreground"
        elif app in cfg.study:
            mode, source = "study", "foreground"
        else:
            mode, source = None, "idle"
        changed = mode != self.scene
        self.scene = mode
        if explicit or (changed and cfg.scenes):
            self.callback("activity", {"mode": mode or "idle", "source": source,
                                       "text": SCENES[mode or "idle"]})

    def choose(self, mode):
        if mode is not None and mode not in SCENES:
            raise ValueError("未知场景")
        self.tick()
        self.timer = None
        self.manual = mode
        self._select(explicit=True)

    def start(self, mode, minutes):
        if mode not in ("study", "work", "rest") or type(minutes) is not int or not 1 <= minutes <= 240:
            raise ValueError("请输入 1 至 240 分钟。")
        self.tick()
        self.timer = mode
        self.minutes = minutes
        self.deadline = self.last + minutes * 60
        self.notice = SCENES[mode] + "计时已开始"
        self._select()

    def stop(self):
        self.tick()
        self.timer = None
        self.notice = "计时已取消"
        self._select()

    def submit(self, progress):
        if type(progress) is not int or not 0 <= progress <= 100:
            raise ValueError("进度须为 0 至 100 的整数。")
        self.progress = progress
        self._event("task_done" if progress == 100 else "progress",
                    f"任务进度 {progress}%", "manual", progress, explicit=True)

    def receive(self, values, errors):
        self.tick()
        self.errors.difference_update(values)
        self.errors.update(errors)
        if "games" in values and values["games"] is not None and self.data.get("games") is not None:
            before, after = self.data["games"], values["games"]
            if before - after:
                self._event("game_end", "游戏已退出。", "game")
            if after - before:
                self._event("game_start", "游戏已启动，玩得开心。", "game")
        task = values.get("task")
        if task and "task" in self.data and task != self.data["task"]:
            _, _, status, progress = task
            kind = "task_done" if status == "completed" else "tool"
            text = "开发任务" + STATUSES[status]
            if progress is not None:
                text += f"，进度 {progress}%"
            self._event(kind, text, "tool", progress, detail=f"{task[0]} · {task[1]}")
        if values.get("git") and self.data.get("git") and values["git"] != self.data["git"]:
            self._event("git", "项目的 Git 状态有变化。", "git", detail=values["git"])
        self.data.update(values)
        self._select()

    def tick(self):
        now = self.clock()
        until = min(now, self.deadline) if self.timer else now
        seconds = max(0, until - self.last)
        self.last = now
        if self.scope.stats and self.scene == "study":
            self.study += seconds
        if self.scope.break_seconds and self.scene in ("study", "work"):
            self.active += seconds
            if self.active >= self.scope.break_seconds and not (self.timer and now >= self.deadline):
                self.active = 0
                self._event("break_reminder", "可以休息一下，放松眼睛。", "focus")
        else:
            self.active = 0
        if self.timer and now >= self.deadline:
            kind = "rest_end" if self.timer == "rest" else "focus_end"
            label = f"{self.minutes} 分钟{SCENES[self.timer]}"
            self.timer = None
            self.active = 0
            self._select()
            self._event(kind, label + "计时结束。", "focus")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="写入 Nivea Robot 开发任务快照。")
    parser.add_argument("--output", required=True)
    parser.add_argument("--tool", default="本地工具")
    parser.add_argument("--id", required=True)
    parser.add_argument("--status", choices=STATUSES, required=True)
    parser.add_argument("--progress", type=int)
    args = parser.parse_args()
    try:
        write_task(args.output, args.id, args.status, args.progress, args.tool)
    except (ValueError, OSError) as error:
        parser.error(str(error))
