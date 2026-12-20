# 普通话输入与本地唤醒

在 Nivea-Robot 根目录运行。文字桥接不需要麦克风依赖。语音方案使用 64 位 Python 3.12 项目虚拟环境。

```powershell
.\.venv\Scripts\python.exe -m pip install numpy==1.26.4 sherpa-onnx==2.0.4 sounddevice==0.5.6
.\.venv\Scripts\python.exe -B tools/prepare_hearing.py
.\.venv\Scripts\python.exe -B tools/prepare_hearing.py --check
.\.venv\Scripts\python.exe -B bridge/test_hearing.py -v
```

首次准备模型会从 [sherpa-onnx 官方发布页](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models) 下载 [SenseVoice int8 2024-07-17](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2)。可用 `--archive 已下载的文件路径` 在离线电脑上安装。`--check` 只检查本地文件，不发起下载。

安装脚本依据 [发布资产元数据](https://api.github.com/repos/k2-fsa/sherpa-onnx/releases/tags/asr-models) 固定下载包的 SHA-256 为 `7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e`，逐项校验并仅安装模型、词表、上游授权说明、README 和普通话样本。安装目录为 `models/asr/`。本地识别首次使用时还会检查权重与词表，不会自动下载、联网或切到云端。更换模型目录时须提供同版文件。模型授权请参阅随附的 LICENSE 及其链接。

## 一次聆听

导入 `bridge/hearing.py` 和创建 `Hearing()` 都不会打开设备。仅在用户主动选择设备时调用 `list_microphones()`，返回的首项用 `None` 表示系统默认输入。列表下标与设备编号可能不同，请传递返回元组中的编号。

- `listen(device_id, cancel, finish, on_level, on_stage)` 应在工作线程调用。每轮使用两个新的 `threading.Event`。设置 `finish` 提前结束并识别已有语音，设置 `cancel` 则放弃本轮。原生推理若已经开始，会在返回后丢弃取消的结果。
- 麦克风成功打开后报告 `recording`，每 20 毫秒上报 0–100 的相对音量。连续 60 毫秒达到 −42 dBFS 视为开始说话，之后低于 −48 dBFS 满 700 毫秒自动结束。每轮最长 8 秒。此规则基于能量，嘈杂环境仍可能误判。
- 麦克风在识别前关闭，随后报告 `recognizing`。本地音频保留在内存中，识别器不保存录音。识别后的文字是否进入记忆库或发送到文字模型由上层对话设置决定。
- `transcribe_wav(path, cancel)` 只处理调用方明确选择的 16 位 PCM WAV，支持单、双声道，8–96 kHz，最长 30 秒。文件识别不需要打开麦克风。无有效语音时抛出 `NoSpeech`，其父类为 `ValueError`。设备和引擎错误抛出中文 `RuntimeError`。

## 可选唤醒词

仅在用户明确开启后运行 `wait_for_wake_word(device_id, cancel, on_level, on_stage, hearing=本地实例)`。它会逐段重复聆听，直至识别到单独一句「你好妮薇娅」或收到取消信号。命中返回 `True`，取消返回 `False`。它接受「你好，妮维亚。」等同音写法，不会将唤醒片段当成后续对话，也不接受云识别实例。关闭功能时应设置取消事件并等待工作线程退出。分段推理期间会有短暂停顿，唤醒后请等下一次录音提示再说指令。

## 可选云识别

仅明确选择 `CloudHearing(endpoint, model, key_env)` 时，单次录音或指定 WAV 才会发往识别服务。使用兼容 `/v1/audio/transcriptions` 的完整 HTTPS 地址，也支持本机回环 HTTP。环境变量提供可选 Bearer 密钥。上传内容为重新编码的单声道 WAV、模型名、语言和 JSON 输出选项，文件名统一为 `utterance.wav`，不发送本地路径和对话记录。

接口须返回带 `text` 的 JSON，响应最多 64 KiB，最长等待 12 秒。不跟随重定向，不自动重试。取消会阻止使用晚到的结果，已发出的音频无法撤回。测试只向回环地址的临时假服务发送合成信号。

## 本机验证范围

在本机用 `robot-speech.exe --wav` 静默生成临时音频，实际识别出「你看到了什么？」「今天天气怎么样？」和「你好，妮维亚。」。第三句命中唤醒词。[官方普通话样例](https://github.com/k2-fsa/sherpa/blob/master/docs/source/onnx/sense-voice/pretrained.rst) 的 `test_wavs/zh.wav` 输出「开饭时间早上9点至下午5点。」。这些是回归样本，不代表现场识别率。测试没有使用真实麦克风、扬声器或外部语音服务。
