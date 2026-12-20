# 本地视觉输入与检测

物体与人脸定位在电脑的 CPU 上运行。导入模块、创建 `Detector`、查看样例和检查模型都不会枚举或打开摄像头。运行时不自动联网下载，模型缺失或校验失败会报告错误。

## 验证

在项目根目录运行以下命令。使用 Python 3.12 的项目虚拟环境，照片读取依赖 Pillow，推理依赖 OpenCV 和 NumPy。

```powershell
.\.venv\Scripts\python.exe -B tools\prepare_sight.py
.\.venv\Scripts\python.exe -B bridge\test_sight.py -v
```

第一条离线检查 2 个模型、2 份许可证和 3 张照片的 SHA-256。若文件缺失，可以显式运行 `tools\prepare_sight.py --download` 从固定版本的上游仓库取回并核验。脚本保留已有文件。若本地文件已损坏，先移走该文件再下载。

第二条用真实公开照片检查语义、坐标、可视化与人数。设备测试使用替身，覆盖失败释放、阻塞超时、取消、限帧和重复打开。测试不会访问真实摄像头。

| 样例 | 本机实际检测结果 | 来源与授权 |
| --- | --- | --- |
| `coffee.png` | 杯子 0.836、餐桌 0.521 | [Rachel Michetti，CC0](https://scikit-image.org/docs/stable/api/skimage.data.html#skimage.data.coffee) |
| `astronaut.png` | 人 0.922，另做一次人脸定位得到 0.938 | [NASA，公共领域](https://scikit-image.org/docs/stable/api/skimage.data.html#skimage.data.astronaut) |
| `chelsea.png` | 猫 0.904 | [Stefan van der Walt，CC0](https://scikit-image.org/docs/stable/api/skimage.data.html#skimage.data.chelsea) |

样例在 `tests/samples/vision/`，取自 [scikit-image v0.23.2](https://github.com/scikit-image/scikit-image/tree/v0.23.2/skimage/data)，按[官方文件清单](https://github.com/scikit-image/scikit-image/blob/v0.23.2/skimage/data/_registry.py)核验。测得两张并排的人像照片对应两个独立的人框和两个脸框。模型不保存身份特征。

本机 Windows，OpenCV 4.11.0、NumPy 1.26.4、Pillow 11.3.0。三个文件分别读取后，在同一实例第二轮检测中，物体检测单帧耗时 158–171 毫秒，人脸定位 7–13 毫秒，不含文件解码。上述数字是这三张照片的实测结果。置信度不能作为准确率，目标过小、遮挡或强逆光都可能导致漏检误检。手机、瓶子和书在类别表中，本轮没有对应实物样例。

## 数据流

- `read_image(path)` 接收单张 JPG、PNG、WebP、BMP，按 EXIF 校正方向，文件上限 24 MiB、图像上限 2400 万像素。
- `Detector.analyze(frame)` 接收 BGR 数组。使用 OpenCV Zoo [YOLOX-S](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/object_detection_yolox) 的 80 类 COCO 权重，按比例缩放后在右侧和下侧补边至 640×640。置信度门槛为 0.40，同类框用 0.50 的 IoU 阈值抑制重复。输出按置信度降序排列，`box` 为相对原图的左、上、右、下坐标，范围 0–1。
- `Detector.faces(frame)` 单独使用 OpenCV Zoo [YuNet](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet)，只返回人脸位置和置信度，没有身份识别。两套模型的 Apache-2.0 和 MIT 原始授权文本随权重保存在 `models/vision/`。
- 过暗或无效图像抛出带中文说明的 `ValueError`。合法画面可能得到空列表。`preview_ppm` 在内存中生成带框的等比预览，最大 240×150。
- 界面取得授权后，才可调用 `camera_frames(device_id, cancel)`。单个桥接进程同时只允许一次采集，打开指定索引，不搜索或切换设备。使用独立进程按需读帧，最多每秒 4 帧、每帧最大 640×480，队列容量为 1。单次读帧超过 5 秒即中止。退出时设置 `cancel` 并关闭生成器，正常路径调用 `release()`，驱动长时间阻塞时结束专用采集进程。摄像头模式尚未做实机验证。
