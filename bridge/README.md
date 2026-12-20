# Nivea Robot 电脑文字桥接

本文介绍第一阶段保留的命令行入口。当前带语音、视觉、电脑事件和共享记忆的统一窗口见 [主说明](../README.md)，两者复用同一套协议和本地记忆表。

在项目根目录运行以下命令。电脑演示只需要 Python 3.10 或更新版本的标准库，以及包内对应的 Windows 程序。桥接自己启动窗口或模拟器，无需提前打开。

```powershell
py -3 -B bridge/bridge.py --demo
py -3 -B bridge/bridge.py --chat --trace
py -3 -B bridge/bridge.py --chat --preview
py -3 -B bridge/bridge.py --chat --preview --voice
```

`--demo` 用内存中的示例偏好演示两轮离线对话，结束时退出。`--chat` 接受逐行输入，默认以规则回显文字。输入「上一句」或「我的偏好」可体验本地记忆。`--trace` 显示底层指令与状态，`--simulator PATH` 可换用其他路径的同版模拟器。重定向输入输出时使用 UTF-8。

## 实时表情与本地朗读

用 `--preview` 将输入同步到实时表情窗口。可以直接输入文字，也可以先双击表情，趁 12 秒聆听计时未结束时发送文字。双击取消、待机、禁用或超时后，带旧编号的答复会被拒绝。已经发往模型的请求无法撤回。退出时在文字窗口输入 `/quit`。

`--voice` 调用包内的 `robot-speech.exe`，通过 Windows 桌面 SAPI 向当前输出设备朗读回复的前 160 字，完整文字仍会显示。朗读取决于已安装的中文音色，最长等待 55 秒。窗口中断会话后，桥接会停止正在播放的子进程。默认不播放。运行 `.\build\robot-speech.exe --check` 可静默检查音色。

## 真实串口

仅当已经确认实物运行本项目固件时，才使用 `py -3 -B bridge/bridge.py --chat --port COM5`，将 COM5 换成实际设备。串口模式需要可选的 pyserial，缺少时可用 `py -3 -m pip install pyserial` 安装。连接使用 115200 波特，不扫描设备。驱动打开端口时仍可能让板卡复位，启动时只重试只读的 `info` 探测。命令超时即断开，不重发动作。窗口、测试模拟器和串口三选一。电脑朗读始终使用电脑输出。

## 试一轮交互

在 `--chat` 窗口逐行输入以下内容。

```text
/remember 称呼=小方块
你好
上一句
/history
/activity study
/hour time
/progress 70
/vision on
/object 40 -15
/pose
/object 10 10
/quit
```

首次观察会消耗授权，第二次观察会收到 `ignored unauthorized`。授权在设备时钟经过 10 秒、进入待机或输入 `/vision off` 时也会撤销。默认的命令行模拟器只有 `/advance 毫秒` 才推进时钟，使用 `/advance 10000` 可测试超时。预览窗口和串口使用实时时钟，不接受 `/advance`。

| 输入 | 本地用途 |
| --- | --- |
| `/help`、`/info`、`/pose` | 查看帮助、会话、姿态和视觉授权 |
| `/wake`、`/sleep`、`/touch`、`/mute`、`/unmute` | 模拟唤醒、待机、触摸和静音。静音时设备会拒绝新会话 |
| `/activity idle`、`work`、`study`、`game` | 手动指定电脑活动，如 `/activity game` |
| `/hour 9`、`/hour time`、`/progress 70` | 设置小时（0–23）、一次性读取电脑当前小时、注入进度（0–100） |
| `/presence 1`、`/sound 80`、`/light 30` | 模拟有人或无人（1 或 0）、音量和亮度（0–100） |
| `/look X Y`、`/object X Y` | 指定注视方向或提交一次已授权观察，坐标范围为 −100 至 100 |
| `/hardware`、`/tilt -30` | 查看设备初始化信息，或模拟左倾。允许 −45° 至 45° |
| `/vision on` 后输入 `/scene circle` 或 `/scene square` | 在内存中构造 80×60 灰度测试帧，按包围盒填充率区分两种几何图形，将坐标交给设备 |
| `/reconnect` | 重新启动模拟器或重开指定串口，保留当前记忆库，不重发上一条命令 |

这些设备指令只在本机或所选串口处理。桥接不采集摄像头、麦克风、屏幕或活动窗口，合成测试帧不出电脑。斜杠指令与普通对话分开处理，模型输出不会作为设备命令执行。测试图检测只适用于这两个样例。设备断开时，下一次交互会提示可用 `/reconnect` 重连。

## 管理记忆

默认使用内存数据库，退出即释放。需要跨次保留时可指定一个专用文件，父目录须存在。

```powershell
py -3 -B bridge/bridge.py --chat --memory "$env:LOCALAPPDATA\NiveaRobot.sqlite3" --history 3
```

- 数据库保留最近 8 轮成功的问答和最多 16 条手动偏好。文件为明文 SQLite，请自行选择私有路径，避免随项目分发。
- `--history N` 控制读取最近几轮，范围为 0 至 8，默认 4。`0` 停用历史读取，成功的问答仍会写入当前记忆库。
- `/remember 键=值` 保存或覆盖偏好，`/memory` 查看偏好，`/forget 键` 移除某一项，`/history` 查看选定的几轮。
- `/clear` 会立即删除当前记忆库中的所有对话和偏好，包括窗口之外的记录。它不删除文件，也不负责安全擦除存储介质。

## 按需连接文字模型

只有 `--chat` 显式指定了接口和模型才会调用模型。以下命令假设你已在本机启动兼容 Chat Completions 的服务，模型名称需替换为实际可用的值。

```powershell
py -3 -B bridge/bridge.py --chat --endpoint http://127.0.0.1:8080/v1/chat/completions --model local-small --model local-large
```

`/model` 列出可选模型，`/model local-large` 切换到同一接口的另一个模型。接口须是完整 HTTPS 地址，或指定 `127.0.0.1`、`[::1]`、`localhost` 的本机 HTTP 地址。不接受 URL 内的用户名、密钥或查询参数，不跟随重定向。若服务要求 Bearer 密钥，可追加 `--key-env NIVEA_API_KEY`，从预先设置的环境变量读取。

默认每次仅发送当前一条文字。只有显式添加 `--share-memory` 才会一并发送偏好和所选历史，可能包含以往运行、离线对话或其他模型的记录。连接前请确认目标服务可信。模型请求总等待时间上限为 15 秒，响应体最多 64 KiB，回答最多 4096 字符。

## 协议和检查

桥接用 `listen` 和 `info` 获取本次会话编号，再依次执行 `think 编号`、生成文字、`speak 编号`、展示文字、`voice-done 编号`。中途发生错误会尝试发送对应编号的 `voice-error`。单次模拟器交换限时 3 秒，超时或断开会停止子进程，以免后续会话错读旧响应。

```powershell
py -3 -B bridge/test_bridge.py -v
py -3 -B bridge/test_serial_link.py -v
```

测试只使用临时记忆库、Python 子进程模拟协议和 HTTP 模拟响应，不需要网络、服务密钥或硬件。
