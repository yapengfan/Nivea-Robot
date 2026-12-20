"""Local synthetic vision fixture. No files, cameras, model calls or network I/O."""

import struct

WIDTH, HEIGHT = 80, 60
HEADER = struct.Struct("<4sHH")


def test_frame(example):
    """Stand-in for a device sending a tiny grayscale frame over a byte stream."""
    if example not in ("circle", "square"):
        raise ValueError("请选择 /scene circle 或 /scene square。")
    cx, cy = (56, 20) if example == "circle" else (20, 36)
    pixels = bytearray(WIDTH * HEIGHT)
    for y in range(cy - 9, cy + 10):
        for x in range(cx - 9, cx + 10):
            if example == "square" or (x - cx)**2 + (y - cy)**2 <= 81:
                pixels[y * WIDTH + x] = 255
    return HEADER.pack(b"SIM1", WIDTH, HEIGHT) + pixels


def locate(frame):
    if (len(frame) != HEADER.size + WIDTH * HEIGHT or
            HEADER.unpack_from(frame) != (b"SIM1", WIDTH, HEIGHT)):
        raise ValueError("模拟图像格式错误。")
    targets = [i for i, value in enumerate(frame[HEADER.size:]) if value >= 128]
    if not targets:
        raise ValueError("模拟图像中未发现目标。")
    xs, ys = zip(*((i % WIDTH, i // WIDTH) for i in targets))
    box = (max(xs) - min(xs) + 1) * (max(ys) - min(ys) + 1)
    name = "方形" if len(targets) / box > 0.9 else "圆形"
    x = round(sum(xs) / len(xs) * 200 / (WIDTH - 1) - 100)
    y = round(sum(ys) / len(ys) * 200 / (HEIGHT - 1) - 100)
    return name, x, y


def observe(robot, example):
    if "vision=1" not in robot.command("pose").split():
        raise ValueError("请先输入 /vision on，授权一次模拟观察。")
    frame = test_frame(example)
    name, x, y = locate(frame)
    # The controller checks the grant again at consumption, including expiry.
    robot.command(f"object {x} {y}")
    print(f"本地合成测试图 {WIDTH}×{HEIGHT}，发现{name}，注视位置 ({x}, {y})。")
