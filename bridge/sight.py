"""Local image and video inputs. Import and construction do not open a device or a model."""

import hashlib
import multiprocessing
import os
from pathlib import Path
import queue
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models" / "vision"
YOLO = "object_detection_yolox_2022nov.onnx"
YUNET = "face_detection_yunet_2023mar.onnx"
MODEL_HASHES = {
    YOLO: "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
    YUNET: "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
}
MAX_PIXELS = 24_000_000
SIZE = 640
THRESHOLD = 0.40

# COCO class order, shared by detections and the preview legend.
LABELS = (
    "person|bicycle|car|motorcycle|airplane|bus|train|truck|boat|traffic light|"
    "fire hydrant|stop sign|parking meter|bench|bird|cat|dog|horse|sheep|cow|"
    "elephant|bear|zebra|giraffe|backpack|umbrella|handbag|tie|suitcase|frisbee|"
    "skis|snowboard|sports ball|kite|baseball bat|baseball glove|skateboard|surfboard|"
    "tennis racket|bottle|wine glass|cup|fork|knife|spoon|bowl|banana|apple|sandwich|"
    "orange|broccoli|carrot|hot dog|pizza|donut|cake|chair|couch|potted plant|bed|"
    "dining table|toilet|tv|laptop|mouse|remote|keyboard|cell phone|microwave|oven|"
    "toaster|sink|refrigerator|book|clock|vase|scissors|teddy bear|hair drier|toothbrush"
).split("|")
NAMES = (
    "人 自行车 汽车 摩托车 飞机 公交车 火车 卡车 船 红绿灯 "
    "消防栓 停车标志 停车计时器 长椅 鸟 猫 狗 马 羊 牛 "
    "大象 熊 斑马 长颈鹿 背包 雨伞 手提包 领带 行李箱 飞盘 "
    "滑雪板 单板滑雪板 球 风筝 棒球棒 棒球手套 滑板 冲浪板 网球拍 瓶子 "
    "高脚杯 杯子 叉子 餐刀 勺子 碗 香蕉 苹果 三明治 橙子 "
    "西兰花 胡萝卜 热狗 披萨 甜甜圈 蛋糕 椅子 沙发 盆栽 床 "
    "餐桌 马桶 电视 笔记本电脑 鼠标 遥控器 键盘 手机 微波炉 烤箱 "
    "烤面包机 水槽 冰箱 书 时钟 花瓶 剪刀 玩具熊 吹风机 牙刷"
).split()


def _dependencies():
    try:
        import cv2
        import numpy as np
    except (ImportError, OSError) as exc:
        raise RuntimeError("视觉组件未就绪，请用项目虚拟环境安装 OpenCV 和 NumPy。") from exc
    return cv2, np


def read_image(path):
    """Decode a single local still image, including Unicode paths and EXIF rotation."""
    cv2, np = _dependencies()
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise RuntimeError("读取照片需要项目虚拟环境中的 Pillow。") from exc
    try:
        source = Path(path)
        if not source.is_file() or source.stat().st_size > 24 * 1024 * 1024:
            raise ValueError("请选择有效的本地图片，文件最大 24 MiB。")
        with Image.open(source, formats=("JPEG", "PNG", "BMP", "WEBP")) as image:
            if image.width * image.height > MAX_PIXELS or getattr(image, "is_animated", False):
                raise ValueError("请选择不超过 2400 万像素的单张静态图片。")
            rgb = np.asarray(ImageOps.exif_transpose(image).convert("RGB"))
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    except (OSError, Image.DecompressionBombError, TypeError, SyntaxError) as exc:
        raise ValueError("图片无法读取，请改用有效的 JPG、PNG、BMP 或 WebP。") from exc


def _validate(frame, cv2, np):
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or
            frame.ndim != 3 or frame.shape[2] != 3 or min(frame.shape[:2]) < 16 or
            frame.shape[0] * frame.shape[1] > MAX_PIXELS):
        raise ValueError("图像无效，需要三通道 BGR 图像，最小边至少 16 像素。")
    sample = cv2.resize(frame, (64, 64), interpolation=cv2.INTER_AREA)
    if cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY).mean() < 16:
        raise ValueError("画面太暗，看不清。请增加光线或检查镜头是否被遮挡。")


def _model_bytes(filename, np):
    # Read once so the exact bytes checked are also the ones parsed by OpenCV.
    try:
        data = (MODELS / filename).read_bytes()
    except OSError as exc:
        raise RuntimeError(f"缺少 {filename}，请运行 tools/prepare_sight.py --download。") from exc
    if hashlib.sha256(data).hexdigest() != MODEL_HASHES[filename]:
        raise RuntimeError(f"视觉模型校验失败，无法使用 {filename}。")
    return np.frombuffer(data, dtype=np.uint8)


def _grid(np):
    cells = []
    for stride in (8, 16, 32):
        side = SIZE // stride
        y, x = np.indices((side, side), dtype=np.float32)
        cells.append(np.stack((x, y, np.full_like(x, stride)), axis=-1).reshape(-1, 3))
    return np.concatenate(cells)


def _item(label, name, score, box):
    return {"label": label, "name": name, "confidence": float(score),
            "box": [max(0.0, min(1.0, float(x))) for x in box]}


class Detector:
    """Lazy CPU models. The caller owns authorization, tracking and frame lifetime."""

    def __init__(self):
        self._net = self._grid = self._faces = None
        self._lock = threading.Lock()

    def analyze(self, frame):
        cv2, np = _dependencies()
        _validate(frame, cv2, np)
        h, w = frame.shape[:2]
        ratio = SIZE / max(h, w)
        width, height = max(1, int(w * ratio)), max(1, int(h * ratio))
        padded = np.full((SIZE, SIZE, 3), 114, np.uint8)
        padded[:height, :width] = cv2.resize(frame, (width, height))
        blob = cv2.dnn.blobFromImage(padded, swapRB=True)
        try:
            with self._lock:
                if self._net is None:
                    net = cv2.dnn.readNetFromONNX(_model_bytes(YOLO, np))
                    net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
                    net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
                    self._grid = _grid(np)
                    self._net = net
                self._net.setInput(blob)
                output = self._net.forward()[0]
        except cv2.error as exc:
            raise RuntimeError("本地物体检测失败，请检查 OpenCV 版本和模型。") from exc
        # Decode only confident cells. Coordinates refer to the unpadded image.
        classes = output[:, 5:]
        scores = output[:, 4] * classes.max(axis=1)
        mask = scores > THRESHOLD
        if not mask.any():
            return []
        cells = self._grid[mask]
        rows = output[mask]
        labels = classes[mask].argmax(axis=1)
        scores = scores[mask]
        centers = (rows[:, :2] + cells[:, :2]) * cells[:, 2:]
        halves = np.exp(rows[:, 2:4]) * cells[:, 2:] * .5
        lt = np.maximum(centers - halves, 0)
        rb = np.minimum(centers + halves, (width, height))
        valid = ((rb - lt) >= 2).all(axis=1)
        if not valid.any():
            return []
        xywh = np.hstack((lt, rb - lt))[valid]
        sizes = np.array([width, height, width, height])
        boxes = np.hstack((lt, rb))[valid] / sizes
        scores, labels = scores[valid], labels[valid]
        keep = cv2.dnn.NMSBoxesBatched(xywh.tolist(), scores.tolist(), labels.tolist(),
                                      THRESHOLD, 0.5)
        return [_item(LABELS[labels[i]], NAMES[labels[i]], scores[i], boxes[i])
                for i in sorted(keep, key=lambda i: -scores[i])]

    def faces(self, frame):
        """Return boxes only. No names, embeddings, identity matching or storage."""
        cv2, np = _dependencies()
        _validate(frame, cv2, np)
        h, w = frame.shape[:2]
        ratio = min(1.0, 480 / max(h, w))
        size = max(1, round(w * ratio)), max(1, round(h * ratio))
        sample = cv2.resize(frame, size, interpolation=cv2.INTER_AREA) if ratio < 1 else frame
        try:
            with self._lock:
                if self._faces is None:
                    self._faces = cv2.FaceDetectorYN.create(
                        "onnx", _model_bytes(YUNET, np), np.empty(0, np.uint8), size, .8, .3)
                self._faces.setInputSize(size)
                _, rows = self._faces.detect(sample)
        except cv2.error as exc:
            raise RuntimeError("本地人脸定位失败，请检查 OpenCV 版本和模型。") from exc
        if rows is None:
            return []
        result = []
        for row in rows:
            x, y, width, height = row[:4]
            box = x / size[0], y / size[1], (x + width) / size[0], (y + height) / size[1]
            result.append(_item("face", "人脸", row[-1], box))
        return sorted(result, key=lambda item: -item["confidence"])


def preview_ppm(frame, detections):
    """Generate a bounded in-memory Tk preview. Never mutate the source."""
    cv2, np = _dependencies()
    h, w = frame.shape[:2]
    scale = min(240 / w, 150 / h)
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    image = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
    for item in reversed(detections):
        x1, y1, x2, y2 = item["box"]
        a, b = round(x1 * (width - 1)), round(y1 * (height - 1))
        c, d = round(x2 * (width - 1)), round(y2 * (height - 1))
        cv2.rectangle(image, (a, b), (c, d), (30, 46, 23), 3)
        cv2.rectangle(image, (a, b), (c, d), (116, 252, 168), 1)
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    return f"P6\n{width} {height}\n255\n".encode("ascii") + rgb.tobytes()


_camera_lock = threading.Lock()
_frame_timeout = 5.0


def _capture(device, output, request, stopped):
    """Child owns the sole camera handle. No enumeration or fallback device."""
    capture = None
    try:
        cv2, _ = _dependencies()
        if stopped.is_set():
            return
        backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
        capture = cv2.VideoCapture(device, backend)
        if not capture.isOpened():
            output.put_nowait("无法打开指定摄像头，请检查设备编号、占用情况和系统权限。")
            return
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        while request.wait() and not stopped.is_set():
            request.clear()
            ok, frame = capture.read()
            if stopped.is_set():
                return
            if not ok or frame is None or not frame.size:
                output.put_nowait("摄像头没有返回画面，设备可能已断开或权限已撤销。")
                return
            h, w = frame.shape[:2]
            ratio = min(1.0, 640 / w, 480 / h)
            if ratio < 1:
                frame = cv2.resize(frame, (max(1, round(w * ratio)), max(1, round(h * ratio))),
                                   interpolation=cv2.INTER_AREA)
            output.put_nowait(frame)
            del frame
    except Exception:
        if not stopped.is_set():
            output.put_nowait("摄像头采集出错，已停止本次观察。")
    finally:
        if capture is not None:
            capture.release()


def _watch_camera(worker, request, stopped, cancel, closed):
    # Also stop at revocation while the caller is processing a yielded frame.
    while not closed.wait(.04) and not cancel.is_set():
        pass
    stopped.set()
    request.set()
    worker.join(.45)
    if worker.is_alive():
        # Some drivers block inside native open/read calls. Reap only this
        # dedicated child, leaving normal exits to VideoCapture.release().
        worker.terminate()
        worker.join(1)


def camera_frames(device_id: int, cancel: threading.Event):
    """Use after a grant only. Set cancel or close() on every exit path."""
    if type(device_id) is not int or not 0 <= device_id < 100:
        raise ValueError("请选择 0 到 99 的摄像头编号。")
    if cancel.is_set():
        return
    if not _camera_lock.acquire(blocking=False):
        raise RuntimeError("已有摄像头会话，请先停止上一轮观察。")
    try:
        ctx = multiprocessing.get_context("spawn")
        output = ctx.Queue(maxsize=1)
        request, stopped = ctx.Event(), ctx.Event()
        worker = ctx.Process(target=_capture, args=(device_id, output, request, stopped),
                             name="NiveaCamera", daemon=True)
        closed = threading.Event()
        watcher = threading.Thread(target=_watch_camera, daemon=True,
                                   args=(worker, request, stopped, cancel, closed))
        try:
            worker.start()
            watcher.start()
            earliest = 0.0
            while not cancel.wait(max(0.0, earliest - time.monotonic())):
                request.set()
                deadline = time.monotonic() + _frame_timeout
                while not cancel.is_set():
                    try:
                        frame = output.get(timeout=.04)
                    except queue.Empty:
                        if cancel.is_set():
                            return
                        if not worker.is_alive():
                            raise RuntimeError("摄像头进程已退出，本次观察已停止。")
                        if time.monotonic() >= deadline:
                            raise RuntimeError("摄像头响应超时，本次观察已停止。")
                        continue
                    if cancel.is_set():
                        return
                    if isinstance(frame, str):
                        raise RuntimeError(frame)
                    earliest = time.monotonic() + .25
                    yield frame
                    del frame
                    break
        finally:
            closed.set()
            if watcher.ident is not None:
                watcher.join()
            elif worker.pid is not None:
                _watch_camera(worker, request, stopped, cancel, closed)
            output.close()
    finally:
        _camera_lock.release()
