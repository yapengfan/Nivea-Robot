"""Isolated PC event tests. No real foreground, game list or input history is read."""

import ctypes
from pathlib import Path
import shutil
import subprocess
import os
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import pc_events as pc


class NativeTests(unittest.TestCase):
    def test_off_by_default(self):
        poller = pc.Poller()
        poller.configure(pc.Scope())
        self.assertIsNone(poller.worker)
        self.assertEqual(pc.sample(pc.Scope()), ({}, []))
        poller.close()

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_query_only_our_own_process(self):
        self.assertRegex(pc._application(os.getpid()), r"(?i)^python.*\.exe$")

    def test_foreground_filter_and_wrap(self):
        def fake_api(lib, func, *args):
            def call(*values):
                if func == "GetForegroundWindow":
                    return 3
                if func == "GetWindowThreadProcessId":
                    values[1]._obj.value = 567
                if func == "GetLastInputInfo":
                    values[0]._obj.tick = 0xffffffff - 1099
                if func == "GetTickCount":
                    return 900
                return 1
            return call
        with patch.object(pc, "_api", fake_api), patch.object(pc, "_application", return_value="editor.exe"):
            self.assertEqual(pc.foreground(("editor.exe",)), "editor.exe")
            self.assertEqual(pc.foreground(("game.exe",)), "")
            self.assertEqual(pc.idle_seconds(), 2)
        self.assertEqual(pc.exe_names("Editor.exe, EDITOR.exe；my game.exe"), ("editor.exe", "my game.exe"))
        for bad in ("", "*", "*.exe", r"C:\test.exe", "a.exe,other.txt"):
            with self.assertRaises(ValueError):
                pc.exe_names(bad)

    def test_process_snapshot_only_keeps_matches_and_closes(self):
        names = iter(["irrelevant.exe", "Game.exe", "game.exe"])

        def api(lib, func, *args):
            if func == "CreateToolhelp32Snapshot":
                return lambda *args: 22
            def next_entry(handle, data):
                name = next(names, None)
                if name:
                    data._obj.name = name
                return bool(name)
            return next_entry
        with patch.object(pc, "_api", api), patch.object(pc, "_close") as close, \
                patch.object(ctypes, "get_last_error", return_value=18, create=True):
            self.assertEqual(pc.running_games(("game.exe",)), {"game.exe"})
            close.assert_called_once_with(22)

    def test_revocation_drops_blocked_sample(self):
        entered, done = threading.Event(), threading.Event()

        def wait_and_return(allowed):
            entered.set()
            done.wait(2)
            return "tool.exe"
        with patch.object(pc, "foreground", wait_and_return), patch.object(pc, "running_games") as games:
            poller = pc.Poller()
            poller.configure(pc.Scope(work=("tool.exe",), games=("demo.exe",)))
            self.assertTrue(entered.wait(2))
            poller.close()
            done.set()
            poller.worker.join(2)
            self.assertFalse(poller.worker.is_alive())
            self.assertIsNone(poller.poll())
            games.assert_not_called()

    @unittest.skipUnless(shutil.which("git"), "Git is unavailable")
    def test_local_git(self):
        with TemporaryDirectory() as tmp:
            def git(*args):
                subprocess.run(["git", "-C", tmp, *args], check=True, capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            git("init", "-q", "--initial-branch=main")
            path = Path(tmp) / "some-private-name.txt"
            path.write_text("test")
            self.assertIn("新增 1", pc.git_summary(tmp))
            git("add", path.name)
            path.write_text("test 2")
            summary = pc.git_summary(tmp)
            self.assertTrue(summary.startswith("main"))
            self.assertIn("暂存 1", summary)
            self.assertIn("修改 1", summary)
            self.assertNotIn("private", summary)
            with self.assertRaises(ValueError):
                pc.git_summary(path)


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.log = []
        self.events = pc.Events(lambda kind, data: self.log.append((kind, data)), lambda: self.now)

    def test_games_foreground_idle_and_explicit_override(self):
        e = self.events
        e.configure(pc.Scope(study=("study.exe",), games=("demo.exe",), idle_seconds=60,
                             feedback=True, scenes=True, stats=True))
        e.receive({"foreground": "study.exe", "games": set(), "idle": 0}, [])
        self.assertEqual(e.scene, "study")
        self.now = 15
        e.receive({"idle": 61}, [])
        self.assertEqual(e.scene, "idle")
        self.assertEqual(e.study, 15)
        e.receive({"games": {"demo.exe"}}, [])
        e.receive({"games": {"demo.exe"}}, [])
        self.assertEqual(e.scene, "game")
        e.choose("rest")
        e.receive({"games": set(), "idle": 0}, [])
        self.assertEqual(e.scene, "rest")
        e.choose(None)
        self.assertEqual(e.scene, "study")
        self.assertEqual([r["type"] for kind, r in self.log if kind == "pc"], ["game_start", "game_end"])
        self.assertTrue(all(not r.get("voice") for _, r in self.log))

    def test_focus_stats_rest_and_cancel(self):
        e = self.events
        e.configure(pc.Scope(break_seconds=60, feedback=True, stats=True))
        e.start("study", 2)
        self.now = 60
        e.tick()
        self.now = 122
        e.tick()
        self.assertEqual(e.study, 120)
        e.start("rest", 1)
        self.now = 182
        e.tick()
        self.assertEqual([r["type"] for _, r in self.log], ["break_reminder", "focus_end", "rest_end"])
        e.start("study", 1)
        e.stop()
        self.now = 250
        e.tick()
        self.assertEqual(len(self.log), 3)
        e.configure(pc.Scope())
        self.assertEqual(e.study, 0)

    def test_real_task_snapshot_and_exact_progress(self):
        e = self.events
        e.configure(pc.Scope(feedback=True, voice=True))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "task.json"
            pc.write_task(path, "build", "started", tool="Codex")
            e.receive({"task": pc.read_task(path), "git": "A"}, [])
            self.assertFalse(self.log)
            e.receive({"git": "B"}, [])
            self.assertNotIn("progress", self.log[-1][1])
            pc.write_task(path, "build", "running", 41, "Codex")
            e.receive({"task": pc.read_task(path)}, [])
            self.assertEqual(self.log[-1][1]["progress"], 41)
            pc.write_task(path, "build", "completed", tool="Codex")
            e.receive({"task": pc.read_task(path)}, [])
            e.receive({"task": pc.read_task(path)}, [])
            self.assertEqual([r["type"] for _, r in self.log], ["git", "tool", "task_done"])
            self.assertNotIn("progress", self.log[-1][1])
            self.assertTrue(self.log[-1][1]["voice"])
            for invalid in (-1, True, 101, 1.5):
                with self.assertRaises(ValueError):
                    pc.write_task(path, "dev", "running", invalid)
            path.write_text('{"other": 1}')
            with self.assertRaises(ValueError):
                pc.write_task(path, "target", "completed")
            self.assertEqual(path.read_text(), '{"other": 1}')

    def test_unlink_restores_robot_activity(self):
        self.events.configure(pc.Scope(work=("editor.exe",), scenes=True))
        self.events.receive({"foreground": "editor.exe"}, [])
        self.assertEqual(self.log[-1][1]["mode"], "work")
        self.events.configure(pc.Scope())
        self.assertEqual(self.log[-1][1]["mode"], "idle")

    def test_explicit_input_and_no_automatic_output(self):
        e = self.events
        e.start("work", 1)
        self.now = 60
        e.tick()
        self.assertFalse(self.log)
        e.choose("rest")
        e.submit(100)
        self.assertEqual(self.log[0][1]["mode"], "rest")
        self.assertEqual(self.log[-1][1]["type"], "task_done")
        self.assertFalse(self.log[-1][1]["voice"])


if __name__ == "__main__":
    unittest.main()
