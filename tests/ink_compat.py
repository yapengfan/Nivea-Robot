"""Run offline against the signed-off Ink 0.1.14 ZIP passed as the only argument."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from shared import InkAdapter, RobotAdapter, SharedService


DIGEST = "a9cc548369055217d25617289c6b386fd204a678f625dfc2e4aa4922ec7c11e4"


def verify(path, temp):
    if sha256(path.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("需要 V0.45 发布包中原版 Nivea-Ink-Windows-Bridge.zip。")
    # Load the exact event parser, projector, validators and framer only.
    # No transport, profile, network client or production collector is started.
    with ZipFile(path) as archive:
        for name in ("calendar_range.py", "calendar_source.py", "sources.py",
                     "protocol/__init__.py", "protocol/validate.py",
                     "protocol/nivea-ink.schema.json", "ble_transport/protocol.py"):
            target = temp / name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(archive.read("Bridge/" + name))
    sys.path.insert(0, str(temp))
    import calendar_source
    import sources
    from protocol.validate import validate, load
    from ble_transport.protocol import encode_json_payload, pack_chunks, HEADER_SIZE

    output = temp / "published"
    with closing(SharedService(temp / "demo.db")) as service:
        robot, ink = RobotAdapter(service), InkAdapter(service)
        text = "复习信号与系统，" * 10 + r"分号;逗号,反斜线\测试"
        task = robot.create("todo", text, event_id="utterance-1")
        robot.create("memory", "不应发送到日历")
        robot.create("study", "明天的课程", day="2099-12-01")
        for phase in ("open", "done", "deleted"):
            if phase == "done":
                task = robot.update(task["id"], task["version"], text, "done")
            elif phase == "deleted":
                robot.delete(task["id"], task["version"])
            packet = ink.publish(output)
            calendar = calendar_source.read_events(output / "shared.ics")
            projected, _ = calendar_source.project(calendar, datetime.now(timezone.utc))
            assert projected == packet["data"]
            assert validate(load((output / "calendar.today.json").read_bytes())) == packet
            forwarded = []
            args = SimpleNamespace(no_media=True, import_dir=output, calendar_source="computer",
                                   weather_place=None, weather_provider=None)
            sources.collect_once(SimpleNamespace(put=forwarded.append, error=lambda *_: None), args)
            assert forwarded == [packet]
            assert len(projected["events"]) == (0 if phase == "deleted" else 1)
            raw = encode_json_payload(packet)
            parts, crc = pack_chunks(1, raw, 160)
            assert b"".join(frame[HEADER_SIZE:] for frame in parts) == raw
            assert crc == zlib.crc32(raw)
            assert "不应发送" not in json.dumps(packet, ensure_ascii=False)
            print(phase, "ICS -> calendar.today, JSON import and BLE framing OK", len(parts))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("ink_compat.py <Nivea-Ink-Windows-Bridge.zip>")
    with TemporaryDirectory() as folder:
        verify(Path(sys.argv[1]), Path(folder))
