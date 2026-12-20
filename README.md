# Nivea Robot · CoreS3 桌面机器人

Nivea Robot 是一款面向 M5Stack CoreS3 标准版的桌面机器人。Windows 模拟器和固件共用 C++ 交互逻辑与 320×240 表情绘制器。没有开发板也能在电脑上体验中文语音、视觉问答、自主行为、电脑联动，以及与 [Nivea Ink](https://github.com/yapengfan/Nivea-Ink) 的待办同步。

**硬件购入前的软件预览版**　已通过 109 项 Python 测试、5 组 C++ 测试和三个固件目标的编译。照片与语音文件已在本机跑通，麦克风、摄像头、扬声器和真实设备联调仍待验证。详见[验收记录](docs/acceptance.md)。

## Windows 快速开始

1. 安装 64 位 Python 3.12，包含 Tk 和 `py` 启动器。语音合成需要 Windows 桌面中文 SAPI 音色。
2. 从 [GitHub Releases](https://github.com/yapengfan/Nivea-Robot/releases) 下载 `Nivea-Robot-Windows-x64.zip` 并完整解压。该包附带 Windows 程序，首次双击 `Setup-Nivea.cmd` 安装依赖并下载校验模型。使用本地模型无需 API 密钥。
3. 双击 [Start-Nivea.cmd](Start-Nivea.cmd) 启动。程序启动时不自动采集音视频。已配置好的电脑可直接从这一步开始。

从仓库克隆或使用 GitHub 自动生成的源码压缩包时，需要 Visual Studio 2022 C++ Build Tools 和 Windows SDK。先运行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools/build.ps1 -Test` 生成桌面与测试程序，再运行 `Setup-Nivea.cmd`。固件的编译方法见下文。

![Windows 统一窗口与离线问答](docs/studio.png)

## 先不打开任何设备

1. 双击 `Start-Nivea.cmd`。在「视觉」页点「示例照片」，等杯子和餐桌的检测框出现。
2. 在 15 秒内切到「语音」，点「生成示例并转写（不播放）」。程序会选择本地识别和离线指令，关闭朗读，用中文合成文件询问“你看到了什么？”。对话页会显示转写和回答。
3. 如需体验本地 AI，在对话页把引擎切回「本机 Qwen 1.5B」。重新加载照片，输入“介绍一下你看到的物体”。描述中的对象和位置来自检测，模型负责补充一般用途。图片不发给模型。
4. 勾选「允许创建共享待办」，输入“添加待办 复习今天的课程”，到「共享」页看 Ink 今日列表。模拟离线后切换完成，再恢复同步，检查上方记录的状态和版本。
5. 在「电脑」页手动提交任务实际百分比或切换场景。未选择任何应用、目录和采集开关时不启动后台采样。

![本机照片与目标定位](docs/vision.png)

## 主窗口操作

| 功能 | 用法与边界 |
| --- | --- |
| 语音 | 轻按 F2 或点「说话」开始，停顿自动结束。长按 F2 超过 0.45 秒可松开结束。点击「说完了」也能提前结束。说话中再按 F2 可打断并重说。默认开启回答朗读，首次发文字前可在「语音」取消。 |
| 多轮与唤醒 | 在语音页单独开启。先说“你好妮薇娅”，等收音提示再说下一句。唤醒只走本地分段识别。连续对话会在播报结束后再收音，没听清时停止续听。 |
| 打断 | Esc 清空待定触摸，停止收音、朗读、唤醒和视觉采集。静音只管语音，仍能打字。休眠及重连会停止音视频。停用电脑采集用电脑页的「全部关闭」。 |
| 表情 | 轻触开心，连续轻触加深点头，双击进入或取消聆听，长按 0.8 秒切换待机。设置页可模拟光线、响声、姿态、近物和疑惑等反馈。 |
| 视觉 | 手动选择摄像头编号。一次观察的取图授权为 10 秒，完成后释放设备，结果保留 15 秒。实时模式持续至关闭、休眠、重连或退出，结果超过 2.5 秒失效。提问不会开启摄像头。 |
| 电脑 | 采集、同步场景、自动反馈、播报、统计可分别开启。工作与学习看白名单前台进程，游戏看指定进程。Git 变更不会被折算成完成百分比。 |
| 记忆 | 当前会话保留最近 8 轮。保存到本机、选择某条共享、授权模型读取分别控制。共享库是独立副本，导出文件为明文。 |
| Ink | 模拟设备支持查看和勾选回传。现有 Ink Bridge 可把共享日历投影到日程页，实物双向操作尚待接入。 |

### 模型与设置

- 默认优先选择 [Qwen2.5-1.5B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF)，通过本机 CPU 运行。模型文件约 1.12 GB。可随时切换至「离线指令」。模型生成内容可能有误，待办操作只响应用户输入中的明确指令。
- 在「配置接口」输入完整对话或识别 URL、模型名与可选的密钥环境变量名。对话兼容 Chat Completions，云识别兼容 multipart audio/transcriptions。允许 HTTPS 和本机回环 HTTP。添加后还需手动选择。选择外部服务时相应文字或单轮音频会发送给它，已经发送的数据无法撤回。唤醒词、摄像头画面不会上传。
- 本地模型能使用当前会话。远程模型默认只收到本条文字。单独勾选本机偏好与最近对话后会扩大上下文。共享分类在「共享 → 模型权限」按具体模型与接口管理。共享授权保存在本机数据库，其余采集开关和接口配置仅本次运行有效。
- 可选启动参数 `--data 目录`、`--memory 旧版SQLite文件`、`--timeouts 12 30 120`。三个秒数分别控制聆听、思考和说话的时限，单项允许 1 至 300。命令行传入接口用 `--endpoint`、可重复的 `--model`、`--key-env` 或 `--asr-endpoint`、`--asr-model`、`--asr-key-env`。不把密钥值放进命令行。

## 迁移、构建与验证

在另一台 Windows x64 电脑请先完整解压，安装带 Tk 和 py 启动器的 Python 3.12，再运行 `Setup-Nivea.cmd`。公开包首次安装需要联网下载依赖和模型。个人备份若带有 `offline-wheels` 和已校验模型，可离线安装。语音合成需要 Windows 桌面中文 SAPI 音色。工作目录已配置时无需重复安装。迁移机器或移动目录后请重建虚拟环境。

```powershell
# 仅校验本地环境和模型
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools/setup.ps1 -Check

# 通过终端启动，便于排查错误
.\.venv\Scripts\python.exe -B bridge/studio.py

# 运行完整桌面回归，亦可双击 Verify-Nivea.cmd
.\.venv\Scripts\python.exe -B tools/verify.py

# 从源码重建 Windows 程序并编译三种固件，不烧录
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools/build.ps1 -Test -Firmware
```

- 只安装识别、视觉和离线指令可运行 `Setup-Nivea.cmd -SkipChat`，后续检查也加 `-SkipChat`。模型不完整时不自动访问云端。正常离线运行无需联网。
- 构建 Windows 程序使用 Visual Studio 2022 C++ Build Tools 和 Windows SDK。固件使用 PlatformIO 与 `platformio.ini` 指定的库。重新编译前先退出模拟器，避免已加载的 DLL 被锁定。
- `pio run` 默认只编译标准 CoreS3。标准版关闭板载音视频。单独的 `cores3-audio-bench` 用于授权后的音量校准与提示音。保留通用无屏 DevKit 目标。各环境的 `firmware.bin` 都是应用镜像，不能当作整片 Flash 镜像。
- 保留第一阶段的 独立预览 `build/robot-preview.exe`、[文字入口](Start-Chat.cmd)、[命令行桥接和串口](bridge/README.md)、[表情图](docs/faces.png)。这些入口可独立诊断原有协议。

## 模块与交付记录

[本轮验收结果与限制](docs/acceptance.md) · [架构和运行时](docs/integration.md) · [语音](docs/hearing.md) · [视觉](docs/sight.md) · [电脑联动与 Codex 事件](docs/pc.md) · [本地记忆](docs/local-memory.md) · [共享服务与 Ink](docs/shared.md) · [CoreS3 媒体格式](docs/media.md) · [设备实测清单](docs/cores3-checklist.md)
