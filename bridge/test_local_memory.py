"""Memory editor tests. Only transient databases created by this suite are used."""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import patch

from dialogue import Memory, offline_reply
import local_memory as local


class LocalMemoryTests(unittest.TestCase):
    def setUp(self):
        self.memory = Memory(history=1)
        self.addCleanup(self.memory.close)
        self.memory.remember("称呼=小方块")
        self.memory.record("问题 1", "回答 1")
        self.memory.record("问题 2", "回答 2")

    def test_legacy_tables_and_roundtrip(self):
        with TemporaryDirectory() as folder:
            db = Path(folder) / "test.db"
            dest = Path(folder) / "备份.json"
            self.assertEqual(len(self.memory.recent()), 1)
            self.assertEqual(len(local.turns(self.memory)), 2)
            local.export_backup(self.memory, dest)
            with closing(Memory(db)) as target:
                target.remember("原值=测试")
                target.db.execute("CREATE TABLE unrelated(id INTEGER)")
                with target.db:
                    target.db.execute("INSERT INTO unrelated VALUES (7)")
                local.restore(target, local.read_backup(dest), expected=local.snapshot(target))
            with closing(Memory(db)) as reopened:
                self.assertEqual(local.snapshot(self.memory), local.snapshot(reopened))
                self.assertEqual(reopened.db.execute("SELECT * FROM unrelated").fetchall(), [(7,)])
                self.assertTrue(offline_reply("你好", reopened).startswith("小方块"))
                local.export_backup(reopened, dest, overwrite=True)
                with self.assertRaises(FileExistsError):
                    local.export_backup(reopened, dest)

    def test_edit_delete_and_stale_data(self):
        m = self.memory
        local.change_pref(m, None, ("颜色", "蓝"))
        local.change_pref(m, ("颜色", "蓝"), ("色调", "青"))
        with self.assertRaises(ValueError):
            local.change_pref(m, ("色调", "青"), ("称呼", "误覆盖"))
        self.assertEqual(m.preferences()["色调"], "青")
        local.change_pref(m, ("色调", "青"), None)
        old = local.turns(m)[0]
        local.change_turn(m, old, ("多行\n问题", "替换回答"))
        with self.assertRaises(ValueError):
            local.change_turn(m, old, None)
        local.change_turn(m, local.turns(m)[1], None)
        self.assertEqual(m.recent(), [("多行\n问题", "替换回答")])

    def test_reject_malformed_backups(self):
        original = local.snapshot(self.memory)
        for bad in [
                {"schemaVersion": True}, {"schemaVersion": 2}, {"type": "unrelated"},
                {"preferences": {"": "bad"}}, {"preferences": {"a": "b"*129}},
                {"preferences": {"a": "\x00"}}, {"preferences": {"a": "\ud800"}},
                {"preferences": {str(i): "value" for i in range(17)}},
                {"turns": original["turns"] * 5}, {"turns": [{"question": "q"}]},
                {"turns": [{"question": 1, "answer": "a"}]}, {"turns": [], "preferences": {}}]:
            with self.assertRaises(ValueError):
                local.restore(self.memory, {**original, **bad}, expected=original)
        with TemporaryDirectory() as folder:
            source = Path(folder) / "invalid.json"
            for bad in (b'{"type":"x","type":"y"}', b"\xff", b"x" * (local.MAX_BYTES + 1)):
                source.write_bytes(bad)
                with self.assertRaises(ValueError):
                    local.read_backup(source)
        self.assertEqual(original, local.snapshot(self.memory))

    def test_restore_rolls_back_on_write_error_or_stale_confirmation(self):
        m = self.memory
        old = local.snapshot(m)
        m.record("新问题", "新回答")
        current = local.snapshot(m)
        with self.assertRaises(ValueError):
            local.restore(m, old, expected=old)
        self.assertEqual(local.snapshot(m), current)
        m.db.execute("""CREATE TRIGGER stop_insert BEFORE INSERT ON nivea_turns
                     BEGIN SELECT RAISE(ABORT, 'test error'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            local.restore(m, old, expected=current)
        self.assertEqual(local.snapshot(m), current)

    def test_hidden_editor_confirms_destructive_actions(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        root.withdraw()
        self.addCleanup(root.destroy)
        editor = local.open_memory(root, self.memory)
        editor.withdraw()
        self.assertIs(editor, local.open_memory(root, self.memory))
        editor.withdraw()
        editor._nickname()
        self.assertEqual(editor.value.get(), "小方块")
        editor.value.set("新称呼")
        editor._save_pref()
        editor._nickname()
        editor.history.selection_set("0")
        editor._pick_turn()
        before = local.snapshot(self.memory)
        with TemporaryDirectory() as folder, patch.object(editor, "_confirm", return_value=False) as ack:
            path = Path(folder) / "replacement.json"
            with closing(Memory()) as replacement:
                replacement.remember("名称=不应覆盖")
                local.export_backup(replacement, path)
            original = path.read_bytes()
            with patch.object(local.filedialog, "askopenfilename", return_value=str(path)), \
                    patch.object(local.filedialog, "asksaveasfilename", return_value=str(path)):
                editor._delete_pref()
                editor._delete_turn()
                editor._import()
                editor._export()
            self.assertEqual(ack.call_count, 4)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(local.snapshot(self.memory), before)
        editor.destroy()
        self.assertEqual(self.memory.preferences(), {"称呼": "新称呼"})


if __name__ == "__main__":
    unittest.main()
