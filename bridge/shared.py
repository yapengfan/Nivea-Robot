"""Nivea local data service v1. No network, BLE, or access to production settings."""

import argparse
from contextlib import contextmanager, closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
from uuid import uuid4


KINDS = ("preference", "memory", "calendar", "todo", "study", "focus",
         "work", "project", "device", "event")
VERSION = 1
MAX_EXPORT = 8 * 1024 * 1024
CHINA = timezone(timedelta(hours=8))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False)


def _digest(value):
    return sha256(_json(value).encode("utf-8")).hexdigest()


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch("[A-Za-z0-9_.:-]{1,128}", value):
        raise ValueError("标识须为 1 至 128 个英文字母、数字或 . _ : - 。")
    return value


def _text(value, maximum, required=True):
    if (not isinstance(value, str) or len(value) > maximum or (required and not value.strip())
            or any(ord(c) < 32 and c not in "\n\t\r" for c in value)):
        raise ValueError(f"文本无效，最多 {maximum} 字。")
    value.encode("utf-8")
    return value.strip()


def _fields(kind, text, status="", day=""):
    if kind not in KINDS:
        raise ValueError("不支持的共享分类。")
    text, status = _text(text, 8192), _text(status, 64, False)
    if day != "":
        try:
            valid = date.fromisoformat(day).isoformat() == day and day != "9999-12-31"
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise ValueError("日期须为有效的 YYYY-MM-DD。")
    return dict(kind=kind, text=text, status=status or ("open" if kind == "todo" else ""), day=day)


def _kinds(values):
    selected = {values} if isinstance(values, str) else set(values)
    if selected.difference(KINDS):
        raise ValueError("不支持的共享分类。")
    return selected


class Conflict(ValueError):
    def __init__(self, item_id, reason="数据已变更，请刷新后再决定是否修改。"):
        self.item_id = item_id
        super().__init__(f"{reason} [{item_id}]")


class Offline(ValueError):
    pass


class SharedService:
    """One transaction per mutation. SQLite serializes independent GUI/CLI writers."""

    def __init__(self, path=":memory:"):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, timeout=5, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            # Namespaced tables only. In particular, don't touch Memory's local
            # tables, database-wide user_version, or the user's journal mode.
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS nr_meta(
                  key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS nr_items(
                  id TEXT PRIMARY KEY, kind TEXT, pos INTEGER, body TEXT, deleted INTEGER);
                CREATE TABLE IF NOT EXISTS nr_devices(
                  device TEXT PRIMARY KEY, online INTEGER, updated_at TEXT, version INTEGER);
                CREATE TABLE IF NOT EXISTS nr_log(
                  seq INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT, event_id TEXT,
                  item_id TEXT, version INTEGER, updated_at TEXT, deleted INTEGER, digest TEXT,
                  UNIQUE(device,event_id));
                CREATE TABLE IF NOT EXISTS nr_cache(
                  device TEXT, id TEXT, kind TEXT, pos INTEGER, body TEXT, deleted INTEGER,
                  PRIMARY KEY(device,id));
                CREATE TABLE IF NOT EXISTS nr_pending(
                  seq INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT, event_id TEXT,
                  item_id TEXT, body TEXT, digest TEXT, UNIQUE(device,event_id));
                CREATE TABLE IF NOT EXISTS nr_policy(
                  model TEXT PRIMARY KEY, kinds TEXT);
            """)
            with self._tx() as db:
                db.executemany("INSERT OR IGNORE INTO nr_meta VALUES(?,?)",
                               (("version", str(VERSION)), ("owner", uuid4().hex)))
                meta = dict(db.execute("SELECT key,value FROM nr_meta"))
                if meta["version"] != str(VERSION):
                    raise ValueError("共享数据库版本不兼容。")
                self.owner = meta["owner"]
        except Exception:
            self.db.close()
            raise

    @contextmanager
    def _tx(self, write=True):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield self.db
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise

    def close(self):
        with self.lock:
            self.db.close()

    def devices(self):
        with self._tx(False) as db:
            return [dict(row) for row in db.execute("SELECT * FROM nr_devices ORDER BY device")]

    def current(self, item_id):
        """Central version, including a text-free tombstone for conflict review."""
        with self._tx(False) as db:
            return _get(db, None, _identifier(item_id))

    def changes(self, since=0, limit=100):
        """Monotonic commit cursor. Receipts contain no old conversation text."""
        if type(since) is not int or since < 0 or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("同步游标或分页大小无效。")
        with self._tx(False) as db:
            return [dict(r) for r in db.execute("""
                SELECT seq,device,event_id,item_id,version,updated_at,deleted FROM nr_log
                WHERE seq>? ORDER BY seq LIMIT ?""", (since, limit))]

    def set_policy(self, model, kinds):
        model = _text(model, 512)
        with self._tx() as db:
            db.execute("INSERT OR REPLACE INTO nr_policy VALUES(?,?)",
                       (model, _json(sorted(_kinds(kinds)))))

    def policies(self):
        with self._tx(False) as db:
            return {row[0]: json.loads(row[1]) for row in db.execute(
                "SELECT model,kinds FROM nr_policy ORDER BY model")}

    def context(self, kinds=(), limit=8, *, model=None):
        """Explicit request intersected with an optional model allowlist."""
        if type(limit) is not int or not 0 <= limit <= 32:
            raise ValueError("上下文条数须为 0 至 32。")
        allowed = _kinds(kinds)
        with self._tx(False) as db:
            if model is not None:
                policy = db.execute("SELECT kinds FROM nr_policy WHERE model=?",
                                    (_text(model, 512),)).fetchone()
                allowed.intersection_update(json.loads(policy[0]) if policy else ())
            if not allowed or not limit:
                return ""
            marks = ",".join("?" for _ in allowed)
            records = []
            for row in db.execute(f"""SELECT body FROM nr_items
                    WHERE deleted=0 AND kind IN ({marks}) ORDER BY pos DESC LIMIT ?""",
                                  (*sorted(allowed), limit)):
                item = json.loads(row[0])
                records.append(dict(kind=item["kind"], text=item["text"][:512],
                                    status=item["status"], day=item["day"]))
            return _json(records) if records else ""

    def export_file(self, path):
        with self._tx(False) as db:
            items = _list(db, None, None)
        data = _json(dict(type="nivea.shared", schemaVersion=VERSION,
                          exportedAt=_now(), items=items)).encode("utf-8")
        if len(data) > MAX_EXPORT:
            raise ValueError("导出内容超过 8 MiB。")
        with Path(path).open("xb") as stream:
            stream.write(data)
        return len(items)

    def import_file(self, path):
        with Path(path).open("rb") as stream:
            raw = stream.read(MAX_EXPORT + 1)
        if len(raw) > MAX_EXPORT:
            raise ValueError("导入内容超过 8 MiB。")
        data = json.loads(raw.decode("utf-8-sig"))
        if (not isinstance(data, dict) or data.get("type") != "nivea.shared"
                or type(data.get("schemaVersion")) is not int
                or data["schemaVersion"] != VERSION or not isinstance(data.get("items"), list)):
            raise ValueError("共享文件不是支持的 v1 格式。")
        count = 0
        with self._tx() as db:
            for entry in reversed(data["items"]):
                if not isinstance(entry, dict) or entry.get("deleted"):
                    raise ValueError("共享记录无效。")
                item_id = _identifier(entry.get("id"))
                fields = _fields(entry.get("kind"), entry.get("text"),
                                 entry.get("status", ""), entry.get("day", ""))
                current = _get(db, None, item_id)
                if current:
                    if current["deleted"] or any(current[k] != v for k, v in fields.items()):
                        raise Conflict(item_id, "导入与现有或已删除记录冲突，本批未导入。")
                    continue
                item = dict(fields, id=item_id, version=1, device="import",
                            updated_at=_now(), deleted=False)
                _commit(db, item, uuid4().hex, _digest(fields))
                count += 1
        return count


def _get(db, cache, item_id):
    if cache is None:
        row = db.execute("SELECT body FROM nr_items WHERE id=?", (item_id,)).fetchone()
    else:
        row = db.execute("SELECT body FROM nr_cache WHERE device=? AND id=?",
                         (cache, item_id)).fetchone()
    return json.loads(row[0]) if row else None


def _list(db, cache, kind):
    query, args = "SELECT body FROM nr_items WHERE deleted=0", []
    if cache is not None:
        query = "SELECT body FROM nr_cache WHERE deleted=0 AND device=?"
        args.append(cache)
    if kind is not None:
        if kind not in KINDS:
            raise ValueError("未知分类。")
        query += " AND kind=?"
        args.append(kind)
    return [json.loads(r[0]) for r in db.execute(query + " ORDER BY pos DESC", args)]


def _commit(db, item, event, digest):
    old = _get(db, None, item["id"])
    if (old and old["deleted"]) or (old["version"] if old else 0) != item["version"] - 1:
        raise Conflict(item["id"])
    seq = db.execute("""INSERT INTO nr_log(device,event_id,item_id,version,updated_at,deleted,digest)
                        VALUES(?,?,?,?,?,?,?)""", (item["device"], event, item["id"],
                        item["version"], item["updated_at"], item["deleted"], digest)).lastrowid
    db.execute("INSERT OR REPLACE INTO nr_items VALUES(?,?,?,?,?)",
               (item["id"], item["kind"], seq, _json(item), item["deleted"]))


class DeviceAdapter:
    def __init__(self, service, device):
        self.service, self.device = service, _identifier(device)
        with service._tx() as db:
            db.execute("INSERT OR IGNORE INTO nr_devices VALUES(?,1,?,1)", (device, _now()))

    def _cache(self, db):
        online = db.execute("SELECT online FROM nr_devices WHERE device=?", (self.device,)).fetchone()
        return None if online[0] else self.device

    def items(self, kind=None):
        with self.service._tx(False) as db:
            return _list(db, self._cache(db), kind)

    def create(self, kind, text, *, status="", event_id=None, day=""):
        return self._write("create", None, 0, event_id, _fields(kind, text, status, day))

    def update(self, item_id, version, text, status, *, day=None, event_id=None):
        return self._write("update", item_id, version, event_id,
                           dict(text=text, status=status, day=day))

    def delete(self, item_id, version, *, event_id=None):
        return self._write("delete", item_id, version, event_id, {})

    def _write(self, action, item_id, version, event, fields):
        event = uuid4().hex if event is None else _identifier(event)
        if action != "create":
            _identifier(item_id)
            if type(version) is not int or version < 1:
                raise ValueError("需要有效记录版本。")
        digest = _digest([action, item_id, version, fields])
        with self.service._tx() as db:
            cache = self._cache(db)
            receipt = db.execute("""SELECT item_id,digest FROM nr_log WHERE device=? AND event_id=?
                UNION ALL SELECT item_id,digest FROM nr_pending WHERE device=? AND event_id=?""",
                                 (self.device, event) * 2).fetchone()
            if receipt:
                if receipt["digest"] != digest:
                    raise Conflict(receipt["item_id"], "同一事件编号对应不同操作。")
                return _get(db, cache, receipt["item_id"])
            if action == "create":
                item_id = uuid4().hex
            else:
                old = _get(db, cache, item_id)
                if not old or old["deleted"] or old["version"] != version:
                    raise Conflict(item_id)
                if action == "delete":
                    fields = dict(kind=old["kind"], text="", status="", day="")
                else:
                    fields = _fields(old["kind"], fields["text"], fields["status"],
                                     old["day"] if fields["day"] is None else fields["day"])
            item = dict(fields, id=item_id, device=self.device, version=version + 1,
                        updated_at=_now(), deleted=action == "delete")
            if cache is None:
                _commit(db, item, event, digest)
            else:
                db.execute("""INSERT INTO nr_pending(device,event_id,item_id,body,digest)
                              VALUES(?,?,?,?,?)""", (cache, event, item_id, _json(item), digest))
                db.execute("""INSERT OR REPLACE INTO nr_cache
                    SELECT ?,?,?,COALESCE(MAX(pos),0)+1,?,? FROM nr_cache WHERE device=?""",
                           (cache, item_id, item["kind"], _json(item), item["deleted"], cache))
            return item

    def set_online(self, online):
        """Persist a disconnect snapshot, or reconnect and replay atomically."""
        if not isinstance(online, bool):
            raise ValueError("在线状态须为布尔值。")
        with self.service._tx() as db:
            cache = self._cache(db)
            if not online and cache is None:
                db.execute("INSERT INTO nr_cache SELECT ?,* FROM nr_items", (self.device,))
            elif online and cache is not None:
                for row in db.execute("SELECT * FROM nr_pending WHERE device=? ORDER BY seq", (cache,)):
                    _commit(db, json.loads(row["body"]), row["event_id"], row["digest"])
                db.execute("DELETE FROM nr_pending WHERE device=?", (cache,))
                db.execute("DELETE FROM nr_cache WHERE device=?", (cache,))
            db.execute("""UPDATE nr_devices SET online=?,updated_at=?,version=version+1
                          WHERE device=?""", (online, _now(), self.device))

    def pending(self):
        with self.service._tx(False) as db:
            return [json.loads(r[0]) for r in db.execute(
                "SELECT body FROM nr_pending WHERE device=? ORDER BY seq", (self.device,))]

    def resolve(self, item_id, choice, remote_version):
        """Resolve one conflict using the exact server version reviewed by the user."""
        if choice not in ("remote", "local"):
            raise ValueError("请选择 remote 或 local。")
        with self.service._tx() as db:
            cache = self._cache(db)
            server = _get(db, None, item_id)
            local = _get(db, cache, item_id)
            if (not cache or not local or not server or server["version"] != remote_version
                    or (choice == "local" and server["deleted"])):
                raise Conflict(item_id)
            if not db.execute("DELETE FROM nr_pending WHERE device=? AND item_id=?",
                              (cache, item_id)).rowcount:
                raise Conflict(item_id, "没有待同步的本地修改。")
            chosen = server
            if choice == "local":
                chosen = dict(local, version=remote_version + 1, updated_at=_now())
                db.execute("""INSERT INTO nr_pending(device,event_id,item_id,body,digest)
                              VALUES(?,?,?,?,?)""", (cache, uuid4().hex, item_id,
                                                     _json(chosen), _digest(chosen)))
            db.execute("UPDATE nr_cache SET body=?,deleted=? WHERE device=? AND id=?",
                       (_json(chosen), chosen["deleted"], cache, item_id))


class RobotAdapter(DeviceAdapter):
    def __init__(self, service, device="robot"):
        super().__init__(service, device)

    def share_turn(self, memory, index):
        """Only an explicitly selected local Memory entry enters the shared data."""
        question, answer = memory.recent()[index]
        return self.create("memory", f"用户：{question}\n机器人：{answer}")

    def share_preference(self, memory, key):
        return self.create("preference", f"{key}={memory.preferences()[key]}")


def _fold(value):
    """RFC 5545 uses octets, not characters, for the 75-byte content line."""
    raw, lines = value.encode("utf-8"), []
    while len(raw) > 75:
        cut = 75
        while raw[cut] & 0xc0 == 0x80:
            cut -= 1
        lines.append(raw[:cut])
        raw = b" " + raw[cut:]
    return b"\r\n".join([*lines, raw]) + b"\r\n"


def _ics(events, now):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Nivea Robot//Local v1//ZH"]
    stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for row in events:
        title = row["title"].replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
        lines.extend(("BEGIN:VEVENT", "UID:" + row["uid"], "DTSTAMP:" + stamp,
                      "DTSTART;VALUE=DATE:" + row["startDate"].replace("-", ""),
                      "DTEND;VALUE=DATE:" + row["endDate"].replace("-", ""),
                      "SUMMARY:" + title, "END:VEVENT"))
    lines.append("END:VCALENDAR")
    content = b"".join(_fold(line) for line in lines)
    if len(content) > 2 * 1024 * 1024:
        raise ValueError("日历超过 Bridge 的 2 MiB 文件限制。")
    return content


def _replace(path, data):
    # The Bridge can read at any time, including during the update.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class InkAdapter(DeviceAdapter):
    """H716 v0.45 has no todo type. Use its all-day calendar projection."""

    def __init__(self, service, device="ink"):
        super().__init__(service, device)

    def _events(self, today, items):
        result = []
        categories = {"todo": "待办", "calendar": "日程", "study": "学习"}
        for item in items:
            if item["kind"] not in categories:
                continue
            status = item["status"]
            category = categories[item["kind"]]
            prefix = {"open": category, "": category, "done": "完成", "doing": "进行中"}.get(
                status, category + "·" + status)
            title = " ".join(f"[{prefix}] {item['text']}".split())[:180]
            day = date.fromisoformat(item["day"]) if item["day"] else today
            uid = "nivea-" + item["id"] + "@shared.local"
            result.append(dict(id=sha256(uid.encode()).hexdigest(), uid=uid, title=title,
                               allDay=True, startDate=day.isoformat(),
                               endDate=(day + timedelta(days=1)).isoformat()))
        return sorted(result, key=lambda row: (row["startDate"], row["id"]))

    @staticmethod
    def _packet(events, now):
        day = now.astimezone(CHINA).date().isoformat()
        rows = [{k: v for k, v in event.items() if k != "uid"}
                for event in events if event["startDate"] == day]
        if len(rows) > 64:
            raise ValueError("今天超过 64 条日程，未发布截断列表。")
        packet = dict(type="calendar.today", schemaVersion=1, source="computer",
                      updatedAt=now.isoformat(timespec="milliseconds"),
                      data=dict(date=day, timezone="Asia/Shanghai", events=rows))
        if len(_json(packet).encode()) > 65536:
            raise ValueError("日程超过 Bridge 的 65536 字节限制。")
        return packet

    def calendar(self):
        now = datetime.now(timezone.utc)
        return self._packet(self._events(now.astimezone(CHINA).date(), self.items()), now)

    def rows(self):
        return [event["title"] for event in self.calendar()["data"]["events"]]

    def today(self):
        """UI mapping. IDs and versions stay outside of the V1 wire payload."""
        day = datetime.now(CHINA).date()
        items = self.items()
        by_uid = {"nivea-" + item["id"] + "@shared.local": item for item in items}
        return [dict(by_uid[e["uid"]], title=e["title"]) for e in self._events(day, items)
                if e["startDate"] == day.isoformat()]

    def publish(self, directory):
        """Write to an explicitly dedicated directory, never a production profile."""
        with self.service._tx() as db:
            if self._cache(db) is not None:
                raise Offline("Ink 模拟端处于离线状态，请先同步后再发布。")
            return self._publish(directory, _list(db, None, None))

    def _publish(self, directory, items):
        root = Path(directory)
        if not str(directory).strip() or str(root).startswith(("\\\\", "//")):
            raise ValueError("需要专用本地目录。")
        root.mkdir(parents=True, exist_ok=True)
        marker = root / ".nivea-shared"
        if not marker.exists():
            if any(root.iterdir()):
                raise ValueError("首次发布请指定新的空目录，以免覆盖已有日历。")
            with marker.open("x", encoding="ascii") as stream:
                stream.write(self.service.owner)
        if marker.is_symlink() or marker.read_text(encoding="ascii") != self.service.owner:
            raise ValueError("目录已由其他数据库使用。")
        now = datetime.now(timezone.utc)
        events = self._events(now.astimezone(CHINA).date(), items)
        packet = self._packet(events, now)
        ics_path = root / "shared.ics"
        # Rewriting the ICS every heartbeat resets the Bridge's paging scope.
        # Compare actual event lines and let its own collector refresh unchanged data.
        ics = _ics(events, now)
        if ics_path.is_symlink():
            raise ValueError("共享日历路径不能是符号链接。")
        old = ics_path.read_bytes() if ics_path.exists() else b""
        if re.sub(rb"(?m)^DTSTAMP:\d{8}T\d{6}Z", b"", old) != re.sub(
                rb"(?m)^DTSTAMP:\d{8}T\d{6}Z", b"", ics):
            _replace(ics_path, ics)
        _replace(root / "calendar.today.json", _json(packet).encode())
        _replace(root / "calendar.today.status.json",
                 _json(dict(online=True, checkedAt=packet["updatedAt"])).encode())
        return packet


def demo():
    with closing(SharedService()) as service:
        robot, ink = RobotAdapter(service), InkAdapter(service)
        ink.set_online(False)
        task = robot.create("todo", "复习今天的课程", event_id="voice-turn-1")
        assert not ink.rows()
        ink.set_online(True)
        print(*ink.rows())
        ink.update(task["id"], task["version"], task["text"], "done")
        print(*ink.rows())
        assert robot.items("todo")[0]["status"] == "done"


def main():
    parser = argparse.ArgumentParser(description="Nivea Robot / Ink 本地数据服务")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--ink-dir", type=Path)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    if args.demo:
        return demo()
    if not args.db or not args.ink_dir:
        parser.error("需要 --demo 或同时指定 --db 与 --ink-dir。")
    with closing(SharedService(args.db)) as service:
        ink = InkAdapter(service)
        while True:
            try:
                packet = ink.publish(args.ink_dir)
                print(packet["updatedAt"], "今日条目", len(packet["data"]["events"]), flush=True)
            except Offline:
                if not args.watch:
                    raise
                print("Ink 模拟端离线，本轮暂停发布。", flush=True)
            if not args.watch:
                break
            time.sleep(15)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
