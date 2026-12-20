"""Single-grant camera/file observations and local, time-limited visual answers."""
from dataclasses import dataclass
from contextlib import closing
from queue import Queue, Empty, Full
from threading import Event, Lock, Thread
from typing import Protocol
import re
import time

import sight
import scene


class LocalDetector(Protocol):
    """An alternative local multimodal engine must return the same normalized boxes."""
    def analyze(self, frame) -> list[dict]: ...
    def faces(self, frame) -> list[dict]: ...


def center(item):
    x1, y1, x2, y2 = item["box"]
    return round(100 * (x1 + x2 - 1)), round(100 * (y1 + y2 - 1))


def overlap(a, b):
    x, y, X, Y = a
    l, t, r, bottom = b
    shared = max(0, min(X, r) - max(x, l)) * max(0, min(Y, bottom) - max(y, t))
    return shared / max(1e-8, (X-x)*(Y-y) + (r-l)*(bottom-t) - shared)


def primary(items, last):
    def score(d):
        bias = {"face": 3, "person": 2}.get(d["label"], 0)
        stick = 0
        if last and d["label"] == last["label"]:
            stick = .6 * overlap(last["box"], d["box"])
        return d["confidence"] + stick + bias
    return max(items, key=score, default=None)


@dataclass
class Observation:
    source: str
    at: float
    timestamp: float
    items: list
    target: dict | None
    issue: str = ""
    grant: object = None

    def summary(self):
        return self.issue or "、".join(f"{d['name']} {d['confidence']:.0%}"
                                    for d in self.items[:5]) or "没有足够把握辨认出物体。"


SOURCES = {"live": "实时摄像头", "once": "摄像头快照", "file": "这张图片", "test": "合成测试图"}


def is_question(text):
    return bool(re.search(r"看[到见着的了]*.{0,4}(什么|啥|哪|谁|吗|没)|左右|左[侧边面]|右[侧边面]|"
                          r"眼前|面前|镜头|摄像头|画面|这张图|周围有|有人吗|有什么东西|在哪[边里儿]", text))


def describe(obs, question):
    if not obs:
        return "现在没有有效画面。请在视觉页授权观察或选择一张图片。"
    source = SOURCES[obs.source]
    target = obs.target
    if not target:
        return source + "中，" + (obs.issue or "我没能可靠地认出物体。")
    if "有人" in question:
        return source + ("里检测到了人。" if target["label"] in ("person", "face")
                         else "里没能可靠地检测到人。")
    if re.search(r"(左|右)[侧边面].{0,3}(什么|啥|谁)", question) and not ("左" in question and "右" in question):
        direction = "左" if "左" in question else "右"
        items = [i for i in obs.items if center(i)[0] * (-1 if direction == "左" else 1) > 15]
        names = "、".join(dict.fromkeys(i["name"] for i in items))
        return f"{source}{direction}边" + ("有" + names + "。" if names else "没有可靠识别的物体。")
    asked = next((n for n in sorted(sight.NAMES + ["人脸"], key=len, reverse=True)
                  if n in question and not (n == "人" and "机器人" in question)), None)
    if "我在" in question or "我在哪" in question:
        asked = "人"
    if asked:
        named = [i for i in obs.items if i["name"] == asked or (asked == "人" and i["label"] == "face")]
        if not named:
            return f"{source}中，没能可靠地检测到{asked}。"
        if "我在" in question:
            return "检测到了人，但我不识别身份，不能确定哪一个是你。"
        target = named[0]
    x, y = center(target)
    side = "左边" if x < -15 else "右边" if x > 15 else "中间"
    if re.search(r"左右|左[侧边面]|右[侧边面]|哪[边里儿]|位置", question):
        return f"按{source}的方向，{target['name']}在{side}。"
    names = list(dict.fromkeys(d["name"] for d in obs.items
                               if d["label"] != "face" or not any(a["label"] == "person" for a in obs.items)))
    return f"从{source}里，我看到了{'、'.join(names[:5])}。{target['name']}在画面{side}。"


class Vision:
    def __init__(self, native, report, detector=None, clock=time.monotonic):
        self.native, self.report, self.clock = native, report, clock
        self.detector: LocalDetector = detector or sight.Detector()
        self.lock, self.camera_lock = Lock(), Lock()
        self.active = self.observation = self.worker = self.ppm = None
        self.here = False
        self.missed = 0
        self.preview = False
        self.status = "未开启。提问不会自动打开摄像头。"
        self.last_gaze = None

    def _presence(self, present):
        if present != self.here:
            self.here = present
            self.native.command(f"presence {int(present)}")
            self.report("presence", present)

    def _clear(self):
        self.observation = self.ppm = self.last_gaze = None
        self.missed = 0
        self._presence(False)

    def stop(self, status="已停止观察。"):
        if self.active:
            self.active[0].set()
        self.active = None
        self.native.command("vision off")
        if self.last_gaze:
            self.native.command("look 0 0")
        self._clear()
        self.status = status

    def close(self):
        self.stop()
        if self.worker:
            self.worker.join(1.6)

    def start(self, source, value, preview=False):
        if source not in SOURCES:
            raise ValueError("未知画面来源")
        self.stop()
        if self.native.command("info")["state"] == "sleeping":
            self.native.command("wake")
        if source != "live" and not self.native.command("vision on"):
            raise RuntimeError("未获得本次观察授权。")
        cancel, events = Event(), Queue(1)
        self.active = cancel, events, source
        self.preview = preview
        self.status = SOURCES[source] + " · 正在分析"
        self.worker = Thread(target=self._run, args=(source, value, cancel, events), daemon=True)
        self.worker.start()

    def _run(self, source, value, cancel, events):
        def send(result):
            while not cancel.is_set():
                try:
                    events.put(result, timeout=.05)
                    return
                except Full:
                    continue

        def analyze(frame):
            at, wall = self.clock(), time.time()
            issue = ""
            with self.lock:
                if cancel.is_set():
                    return
                try:
                    detections = self.detector.analyze(frame) + self.detector.faces(frame)
                except ValueError as e:
                    detections, issue = [], str(e)
            items = [d for d in detections if .50 <= d["confidence"] <= 1
                     and all(0 <= v <= 1 for v in d["box"])
                     and d["box"][0] < d["box"][2] and d["box"][1] < d["box"][3]]
            ppm = sight.preview_ppm(frame, items) if self.preview and not cancel.is_set() else None
            send((Observation(source, at, wall, items, None, issue), ppm))

        try:
            if source == "file":
                analyze(sight.read_image(value))
            elif source == "test":
                name, x, y = scene.locate(scene.test_frame(value))
                box = [(x + 80)/200, (y + 80)/200, (x + 120)/200, (y + 120)/200]
                item = dict(label=value, name=name, box=box, confidence=1.)
                send((Observation(source, self.clock(), time.time(), [item], None), None))
            else:
                with self.camera_lock:
                    if cancel.is_set():
                        return
                    with closing(sight.camera_frames(value, cancel)) as frames:
                        if source == "once":
                            frame = next(frames)
                        else:
                            for frame in frames:
                                if cancel.is_set():
                                    return
                                analyze(frame)
                if not cancel.is_set():
                    if source == "once":
                        analyze(frame)
                    else:
                        send("摄像头已断开。")
        except Exception as e:
            send(str(e) if isinstance(e, (RuntimeError, ValueError)) else "观察失败，请检查设备或重试。")

    def recent(self):
        obs = self.observation
        if obs and self.clock() - obs.at < (2.5 if obs.source == "live" else 15):
            return obs
        return None

    def tick(self, state):
        if state == "sleeping" and (self.active or self.observation):
            self.stop("睡眠已关闭观察。")
        if self.observation and not self.recent():
            self._clear()
            self.status = "上一帧已过期。"
        if not self.active:
            return
        cancel, events, source = self.active
        live = source == "live"
        if not live and self.native.command("pose")["vision"] != "1":
            self.stop("本次观察授权已过期。")
            return
        try:
            result = events.get_nowait()
        except Empty:
            return
        if isinstance(result, str):
            self.stop(result)
            self.report("提示", result)
            return
        obs, ppm = result
        obs.grant = cancel
        if live and self.clock() - obs.at >= 2.5:
            return
        obs.target = primary(obs.items, self.observation.target if self.observation else None)
        if not live:
            self.active = None
            cancel.set()
        if obs.target:
            x, y = center(obs.target)
            if live and self.last_gaze:
                x, y = (round(.6*a+.4*b) for a, b in zip((x, y), self.last_gaze))
            self.last_gaze = (x, y)
            if not self.native.command(f"{'look' if live else 'object'} {x} {y}"):
                self.stop("未获授权，已丢弃结果。")
                return
        else:
            if not live:
                self.native.command("vision off")
            if self.last_gaze:
                self.native.command("look 0 0")
            self.last_gaze = None
        if live:
            found = any(d["label"] in ("person", "face") for d in obs.items)
            self.missed = 0 if found else self.missed + 1
            if found or self.missed >= 3:
                self._presence(found)
        if not self.observation or bool(obs.target) != bool(self.observation.target):
            self.native.command("react curious" if obs.target else "react puzzled")
        self.observation = obs
        self.ppm = ppm if self.preview else None
        self.status = (SOURCES[source] + " · " + time.strftime("%H:%M:%S", time.localtime(obs.timestamp))
                       + "\n" + obs.summary())
