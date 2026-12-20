"""Temporary stores only. Never use the user's Robot or Ink profiles."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from dialogue import Memory
from companion import Companion
from shared import Conflict, InkAdapter, KINDS, Offline, RobotAdapter, SharedService


class SharedTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / "shared.db"
        self.service = SharedService(self.path)
        self.addCleanup(self.service.close)
        self.robot, self.ink = RobotAdapter(self.service), InkAdapter(self.service)

    def test_local_explicit_selection_and_model_policy(self):
        with closing(Memory(self.path)) as memory:
            memory.remember("称呼=小方块")
            memory.remember("私人=不要共享")
            memory.record("第一句", "不选择这条")
            memory.record("第二句", "只选择这条")
            self.assertEqual(self.robot.items(), [])
            self.robot.share_turn(memory, 1)
            self.robot.share_preference(memory, "称呼")
            self.assertEqual(len(self.ink.items()), 2)
            self.assertEqual(self.service.context(), "")
            self.assertNotIn("不选择", self.service.context(KINDS))
            self.assertNotIn("不要共享", self.service.context(KINDS))
            self.service.set_policy("A", ("preference",))
            self.assertEqual(self.service.context(KINDS, model="B"), "")
            self.assertIn("称呼", self.service.context(KINDS, model="A"))
            self.assertNotIn("第二句", self.service.context(KINDS, model="A"))
            self.service.set_policy("A", ())
            self.assertEqual(self.service.context(KINDS, model="A"), "")
            self.assertEqual(self.ink.rows(), [])
            row = self.robot.items("memory")[0]
            self.ink.delete(row["id"], row["version"])
            self.assertNotIn("第二句", self.service.context(KINDS))
            self.assertEqual(memory.recent()[1], ("第二句", "只选择这条"))
            self.assertEqual(memory.preferences()["私人"], "不要共享")

    def test_voice_todo_and_replay(self):
        def create():
            return self.robot.create("todo", "复习电路", event_id="voice-7")
        task = create()
        self.assertEqual(create(), task)
        self.assertEqual(self.ink.rows(), ["[待办] 复习电路"])
        with self.assertRaises(Conflict):
            self.robot.create("todo", "新内容", event_id="voice-7")
        edit = self.ink.update(task["id"], 1, "复习电路", "done", event_id="ack-1")
        self.assertEqual(self.ink.rows(), ["[完成] 复习电路"])
        self.assertEqual(self.robot.items(), [edit])
        self.assertEqual(create(), edit)
        self.robot.delete(task["id"], 2)
        self.assertTrue(create()["deleted"])
        self.assertEqual(self.ink.rows(), [])
        changes = self.service.changes()
        self.assertEqual([r["version"] for r in changes], [1, 2, 3])
        self.assertEqual(self.service.changes(changes[0]["seq"]), changes[1:])
        self.assertTrue(changes[-1]["deleted"])
        self.assertNotIn("复习电路", str(changes))

    def test_transcribed_intent_and_offline_display(self):
        talk = SimpleNamespace(native=SimpleNamespace(command=None), log=None)
        app = Companion(talk, self.robot, lambda: None)
        phrase = "请帮我创建一条共享待办，复习电路。"
        app.intent(phrase)
        self.assertEqual(self.ink.today(), [])
        app.grant_tasks = True
        app.intent(phrase)
        app.intent(phrase)
        self.assertEqual(self.ink.rows(), ["[待办] 复习电路"])
        self.ink.set_online(False)
        with self.assertRaises(Offline):
            self.ink.publish(self.folder / "offline")
        record = self.ink.today()[0]
        self.ink.update(record["id"], record["version"], record["text"], "done")
        self.assertEqual(self.robot.items()[0]["status"], "open")
        self.ink.set_online(True)
        self.assertEqual(self.robot.items()[0]["status"], "done")

    def test_durable_offline_queue_and_reconnect(self):
        self.ink.set_online(False)
        self.robot.create("todo", "联网创建")
        task = self.ink.create("todo", "断线创建", event_id="e1")
        self.ink.create("todo", "断线创建", event_id="e1")
        self.ink.update(task["id"], 1, "断线修改", "done", event_id="e2")
        self.assertEqual(self.robot.items("todo")[0]["text"], "联网创建")
        with closing(SharedService(self.path)) as second:
            restored = InkAdapter(second)
            self.assertEqual(restored.rows(), ["[完成] 断线修改"])
            self.assertEqual(len(restored.pending()), 2)
            restored.set_online(True)
            self.assertEqual(restored.pending(), [])
            self.assertCountEqual(restored.rows(), ["[完成] 断线修改", "[待办] 联网创建"])
        self.assertEqual(self.robot.items(), self.ink.items())
        self.assertEqual(len(self.service.changes()), 3)
        self.assertTrue(all(r["online"] for r in self.service.devices()))

    def test_reconnect_conflict_no_partial_commit(self):
        task = self.robot.create("todo", "初稿")
        self.ink.set_online(False)
        self.ink.create("todo", "另一条")
        self.ink.update(task["id"], 1, "离线版本", "open")
        self.robot.update(task["id"], 1, "在线版本", "done")
        with self.assertRaises(Conflict) as err:
            self.ink.set_online(True)
        self.assertEqual(err.exception.item_id, task["id"])
        self.assertEqual(len(self.robot.items()), 1)
        self.assertEqual(len(self.ink.pending()), 2)
        with self.assertRaises(Conflict):
            self.ink.resolve(task["id"], "local", 1)
        self.ink.resolve(task["id"], "local", 2)
        self.ink.set_online(True)
        self.assertEqual(self.robot.items()[0]["text"], "离线版本")
        self.assertEqual(self.robot.items()[0]["version"], 3)
        self.ink.set_online(False)
        self.ink.update(task["id"], 3, "旧记录", "done")
        self.robot.delete(task["id"], 3)
        with self.assertRaises(Conflict):
            self.ink.set_online(True)
        with self.assertRaises(Conflict):
            self.ink.resolve(task["id"], "local", 4)
        self.ink.resolve(task["id"], "remote", 4)
        self.ink.set_online(True)
        self.assertEqual(self.ink.rows(), ["[待办] 另一条"])

    def test_two_writers_compare_and_swap(self):
        item = self.robot.create("work", "最新任务")
        gate = threading.Barrier(2)

        def write(adapter_type):
            with closing(SharedService(self.path)) as other:
                peer = adapter_type(other)
                gate.wait(timeout=4)
                try:
                    peer.update(item["id"], 1, peer.device, "active")
                    return "ok"
                except Conflict:
                    return "conflict"

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(write, (RobotAdapter, InkAdapter)))
        self.assertCountEqual(results, ["ok", "conflict"])
        self.assertEqual(len(self.service.changes()), 2)

    def test_import_export_and_rollback(self):
        for kind in KINDS:
            self.robot.create(kind, f"示例 {kind}")
        export = self.folder / "data.json"
        self.assertEqual(self.service.export_file(export), len(KINDS))
        with self.assertRaises(FileExistsError):
            self.service.export_file(export)
        with closing(SharedService()) as copied:
            self.assertEqual(copied.import_file(export), len(KINDS))
            self.assertEqual(copied.import_file(export), 0)
            self.assertEqual(InkAdapter(copied).rows(), self.ink.rows())
        data = json.loads(export.read_bytes())
        data["items"][0]["text"] = "冲突"
        data["items"].append(dict(data["items"][0], id="new"))
        export.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(Conflict):
            self.service.import_file(export)
        self.assertEqual(len(self.robot.items()), len(KINDS))

    def test_projection_filters_and_escaping(self):
        self.robot.create("study", "课程，" * 70 + "\nBEGIN:VEVENT\\;")
        self.robot.create("calendar", "明天", day="2099-12-01")
        self.robot.create("preference", "绝不输出这个")
        packet = self.ink.calendar()
        self.assertEqual(len(packet["data"]["events"]), 1)
        target = self.folder / "generated"
        self.ink.publish(target)
        saved = (target / "shared.ics").read_bytes()
        self.assertTrue(all(len(line) <= 75 for line in saved.split(b"\r\n")))
        self.assertNotIn("绝不输出这个", saved.decode())
        self.assertEqual(saved.count(b"\r\nBEGIN:VEVENT\r\n"), 2)
        with self.assertRaises(ValueError):
            self.ink.publish(self.folder)
        with closing(SharedService()) as other, self.assertRaises(ValueError):
            InkAdapter(other).publish(target)
        self.assertEqual(saved, (target / "shared.ics").read_bytes())

    def test_existing_robot_database_survives(self):
        existing = self.folder / "old.db"
        with closing(Memory(existing)) as memory:
            memory.remember("旧值=保留")
            memory.record("问", "答")
            memory.db.execute("PRAGMA user_version=9")
        with closing(SharedService(existing)) as service:
            self.assertEqual(RobotAdapter(service).items(), [])
            RobotAdapter(service).create("todo", "共享内容")
        with closing(Memory(existing)) as memory:
            self.assertEqual(memory.recent(), [("问", "答")])
            self.assertEqual(memory.preferences(), {"旧值": "保留"})
        with closing(sqlite3.connect(existing)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 9)


if __name__ == "__main__":
    unittest.main()
