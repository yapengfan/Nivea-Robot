"""Bounded local memory, deterministic offline replies and optional text models."""

import http.client
import json
import os
import sqlite3
from urllib.parse import urlsplit

from channel import bounded


class Memory:
    def __init__(self, path=":memory:", history=4):
        self.history = history
        self.db = sqlite3.connect(path, timeout=2)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS nivea_turns (
                id INTEGER PRIMARY KEY, question TEXT, answer TEXT
            );
            CREATE TABLE IF NOT EXISTS nivea_prefs (
                name TEXT PRIMARY KEY, value TEXT
            );
        """)

    def close(self):
        self.db.close()

    def remember(self, item):
        name, _, value = (part.strip() for part in item.partition("="))
        if not 1 <= len(name) <= 32 or not 1 <= len(value) <= 128:
            raise ValueError("用 /remember 键=值，键限 32 字，值限 128 字。")
        prefs = self.preferences()
        if name not in prefs and len(prefs) >= 16:
            raise ValueError("最多 16 条偏好，请先用 /forget 删除一条。")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO nivea_prefs VALUES (?, ?)", (name, value))

    def preferences(self):
        return dict(self.db.execute("SELECT name, value FROM nivea_prefs ORDER BY name"))

    def forget(self, name):
        with self.db:
            self.db.execute("DELETE FROM nivea_prefs WHERE name = ?", (name,))

    def clear(self):
        with self.db:
            self.db.execute("DELETE FROM nivea_turns")
            self.db.execute("DELETE FROM nivea_prefs")

    def record(self, question, answer):
        with self.db:
            self.db.execute("INSERT INTO nivea_turns(question, answer) VALUES (?, ?)",
                            (question, answer))
            self.db.execute("""DELETE FROM nivea_turns WHERE id NOT IN
                               (SELECT id FROM nivea_turns ORDER BY id DESC LIMIT 8)""")

    def recent(self):
        rows = self.db.execute("""SELECT question, answer FROM nivea_turns
                                  ORDER BY id DESC LIMIT ?""", (self.history,))
        return list(rows)[::-1]


def offline_reply(question, memory):
    prefs = memory.preferences()
    name = prefs.get("称呼", "朋友")
    if question == "上一句":
        turns = memory.recent()
        return "你上一句说的是「" + turns[-1][0] + "」" if turns else "没有可用的上一句。"
    if question == "我的偏好":
        return "，".join(f"{k}={v}" for k, v in prefs.items()) or "还没有记录偏好。"
    return f"{name}，收到「{question}」。这是离线文字回显。"


class Models:
    """Only explicitly selected history is ever included in an HTTP request."""

    def __init__(self, endpoint, names, key_env=None, share_memory=False):
        url = urlsplit(endpoint)
        local = url.hostname in ("127.0.0.1", "::1", "localhost")
        if (not url.hostname or url.scheme not in ("http", "https")
                or (url.scheme == "http" and not local)
                or url.username is not None or url.query or url.fragment
                or not url.path.strip("/") or "\\" in endpoint
                or not endpoint.isascii() or not endpoint.isprintable() or " " in endpoint):
            raise ValueError("请提供完整 HTTPS 接口地址或本机 HTTP 地址，省略凭据、查询和片段。")
        if not names or any(not name.strip() for name in names):
            raise ValueError("请指定至少一个有效的 --model。")
        self.names, self.name = names, names[0]
        self.url, self.port = url, url.port
        self.share_memory = share_memory
        self.key = os.environ.get(key_env) if key_env else None
        if key_env and (not self.key or not self.key.isascii() or not self.key.isprintable()):
            raise ValueError("请检查 --key-env 指定的环境变量。")

    def select(self, name):
        if name not in self.names:
            raise ValueError("只能选择启动时用 --model 指定的模型。")
        self.name = name

    def reply(self, question, memory):
        messages = []
        if self.share_memory:
            prefs = memory.preferences()
            if prefs:
                messages.append({"role": "user", "content": "已确认的偏好 " +
                                 json.dumps(prefs, ensure_ascii=False)})
            for previous, answer in memory.recent():
                messages.extend([{"role": "user", "content": previous},
                                 {"role": "assistant", "content": answer}])
        messages.append({"role": "user", "content": question})
        body = json.dumps({"model": self.name, "messages": messages,
                           "stream": False}, ensure_ascii=False).encode("utf-8")
        try:
            # Socket timeouts alone do not bound slow trickles of response data.
            return bounded(lambda: self._post(body), 15)
        except (OSError, http.client.HTTPException, KeyError, IndexError, TypeError,
                ValueError, RecursionError):
            raise ValueError("模型连接超时、连接失败或响应无效。") from None

    def _post(self, body):
        # A single request. Never follow a redirect carrying credentials or text.
        connection = (http.client.HTTPSConnection if self.url.scheme == "https"
                      else http.client.HTTPConnection)
        client = connection(self.url.hostname, self.port, timeout=10)
        try:
            headers = {"Content-Type": "application/json"}
            if self.key:
                headers["Authorization"] = f"Bearer {self.key}"
            client.request("POST", self.url.path, body, headers)
            response = client.getresponse()
            if response.status != 200:
                raise ValueError()
            data = response.read(65537)
            if len(data) > 65536:
                raise ValueError()
            text = json.loads(data)["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip() or len(text) > 4096:
                raise ValueError()
            # Treat model output as display text, never as protocol commands.
            clean = " ".join("".join(c for c in line if c.isprintable())
                             for line in text.splitlines()).strip()
            if not clean:
                raise ValueError()
            return clean
        finally:
            client.close()
