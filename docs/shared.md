# Robot 与 Ink 的本地共享服务 v1

## 先试一轮

1. 在电脑模拟器的「对话」页勾选「允许创建共享待办」。打字或说「请帮我创建一条共享待办，复习电路」。
2. 切到「共享」页。上方能看到待办原文和版本，下方的 Ink 今日列表显示「[待办] 复习电路」。
3. 点「模拟离线」，在 Ink 列表选中它，点「切换完成」。下方显示「[完成] 复习电路」，上方仍是待办状态。
4. 点「恢复同步」，上方状态随之更新。如果断线期间双方都改过这条记录，窗口会显示两个版本供选择。

只需要测试数据同步时，在项目目录运行以下命令。它使用临时内存库，不开启声音、摄像头、网络或蓝牙。

    py -3 -B bridge/shared.py --demo

这条路径测试的是两端适配器。模拟 Ink 上的勾选回传属于软件原型，现有 H716 的日程页只展示内容。

## 自己决定哪些数据共享

| 范围 | 默认位置 | 读取和删除边界 |
| --- | --- | --- |
| 当前会话 | 电脑内存中的最近 8 轮 | 在「选择对话」中选一轮，确认文字后才复制到共享库。关闭会话释放临时上下文 |
| 设备本地记忆 | 电脑模拟器默认使用 data/robot.sqlite | 旧版 dialogue.Memory 仍读写 nivea_turns 和 nivea_prefs。可通过「选择偏好」单独分享称呼或偏好 |
| 共享数据 | 电脑模拟器默认使用 data/shared.sqlite | 两个本地适配器使用同一服务，默认不允许模型读取。共享记录是独立副本，删掉本地原文不会删除已共享副本，反之亦然 |

主程序允许自定义数据目录和本地记忆文件。共享库使用 SQLite 的 nr_ 前缀独立表，不扫描旧数据库，也不自动迁移偏好、会话、历史或配对资料。即便 API 使用者将两个服务指向同一测试数据库，原表和 SQLite 的 user_version 也保留原值。

「共享」页支持按类别查看、新增、编辑、删除。待办、日程和学习计划支持日期，填写 YYYY-MM-DD。没有指定日期时按每天展示处理，已完成事项仍显示「完成」，直到移除或改为指定日期。当前版本按全天事项投影，暂不解析自然语言里的日期、精确时刻和重复规则。

「导出」将所有已提交、未删除的共享记录保存到新的明文 JSON 文件，类型为 nivea.shared，schemaVersion 为 1，最大 8 MiB。离线端未提交的修改需先同步。导入保留记录 ID、分类、文字、日期和业务状态，在目标库按导入设备的第 1 版记录。相同记录自动跳过，同 ID 不同内容或撞上删除记录则整批回滚。导出不含本地记忆、会话、模型授权、设备缓存或日志。导入后的内容适用本机已有授权。请把文件放在私有目录，删除库内记录不会撤回已导出的文件或已发出的模型请求。

「模型权限」按模型名称及其接口分别保存允许读取的分类。勾选并保存后，下一次需要模型回答的问题可携带授权范围内最近 8 条共享资料，每条文字最多 512 字。可以切换到之前配置过的模型，点击「全部取消」再保存以撤销。处理本机指令时无需请求模型。远程模型可收到你允许的内容，请先确认接口可信。此授权独立于对话页允许模型读取本机偏好及对话的开关。

## 连接已有 Ink Bridge

核对基线为 Nivea Ink V0.45 的 Windows Bridge 0.1.14。包内 calendar_source.py 直接读取本地 ICS，calendar_range.py 按 Asia/Shanghai 划分日期。sources.py 也能从显式导入目录读取 calendar.today。protocol/nivea-ink.schema.json 不含专门的待办消息。ble_publisher.py 负责业务包、nivea.calendar.snapshot 和按需范围消息，ble_transport/protocol.py 负责分帧与 CRC。H716 的 sync_view.cpp 和 pages.cpp 将全天事项投影到今日日程。

本项目沿用这条路径。每条待办、学习计划或日程映射为一个带稳定 UID 的全天 VEVENT，状态放进标题，结束日取次日。标题最长 180 字。其它分类、历史、密钥和授权都不会写入日历。设备真实字体及可见长度仍受固件限制。

- 手动发布时点「发布日历」，首次选择新的空目录。服务会写入 shared.ics、calendar.today.json、calendar.today.status.json 和目录标记 .nivea-shared。后续只能用同一共享库更新此目录。每个文件独立原子替换。
- 持续发布时先启动过一次模拟器，再在项目根目录运行下方命令。自定义过数据目录时替换数据库路径。按 Ctrl+C 结束。程序每 15 秒更新文件。模拟 Ink 离线时暂停，重新上线后继续。日期变化会重新计算滚动事项。

      py -3 -B bridge/shared.py --db data/shared.sqlite --ink-dir data/ink-out --watch

- 已有 Bridge 若使用本地日历，可以在其日历设置中选择生成的 shared.ics，约每 20 秒重新检查。旧版一次读取一个日历源，切换前请记下原设置。共享服务不会改写原日历、合并原日历、启动旧 Bridge 或更改其配对。
- 另一种路径适合已部署显式文件导入的 Bridge，使用其 --import-dir 指向输出目录，并选择 --calendar-source computer。带时戳的心跳仅代表转发文件更新，旧 Bridge 以 45 秒为在线判断窗口，单次手动发布不足以维持心跳。ICS 与显式文件导入二选一。
- 旧版 calendar.today 每天最多 64 项，消息最多 65536 字节，ICS 文件最多 2 MiB。超限时服务报错并保留上次文件。官方时间戳精度为毫秒。单次发布只生成本地资料，不代表蓝牙已连接或实屏已接收。

## 本地接口

服务通过 Python 标准库调用，也支持 GUI 和持续发布进程并发打开同一个本机数据库。无网络监听。以下示例在 bridge 目录使用内存库，不接触使用者资料。

    from shared import SharedService, RobotAdapter, InkAdapter

    service = SharedService()
    robot = RobotAdapter(service, "robot:desk1")
    ink = InkAdapter(service, "ink:desk1")
    item = robot.create("todo", "复习电路", event_id="voice-0001")
    print(ink.rows())
    ink.update(item["id"], item["version"], item["text"], "done")
    print(robot.items("todo"))
    print(service.context(["todo"], model="demo"))  # 未授权，返回空字符串
    service.close()

| 接口 | 用法 |
| --- | --- |
| create、update、delete | 新建提供分类和文字，可选 status、day、event_id。编辑传 ID、读取时的版本、文字、状态和可选日期。删除同样校验版本。状态 open、doing、done 分别表示待办、进行中和完成 |
| items、current、changes | 设备的 items(kind) 读取当前设备视图。service.current(id) 读取中央版本。service.changes(since, limit) 按提交序号返回元数据增量。保存最后一条 seq 作为下次游标 |
| set_online、pending、resolve | 断线时冻结设备视图，修改进入持久队列。上线时按顺序原子重放，冲突时整批回滚保留队列。核对冲突版本后调用 resolve(id, "remote" 或 "local", 看到的中央版本) 再上线。已删除的记录不允许被旧修改复活 |
| devices | 显示逻辑设备 ID、模拟在线状态、状态更新时间和版本。该状态不探测物理蓝牙，也不读取旧配对 |
| set_policy、policies、context | 上层获得用户许可后调用 set_policy(model, kinds)。指定 model 时，实际可见范围是请求分类和该模型授权的交集。省略 model 是供受信任的本地管理代码查询显式选择分类的入口。调用模型必须传入模型标识 |
| InkAdapter.today、rows、calendar、publish | 分别返回可交互的今日列表、标题、严格的 V1 业务包，以及写入指定目录后的业务包 |

分类为 preference、memory、calendar、todo、study、focus、work、project、device、event。设备可使用独立 ID。每次提交记录来源设备、UTC 时间、记录版本和全局提交序号。离线时间戳保留事件产生时刻，排序与恢复采用提交序号。写入时在 SQLite 事务中比较版本，避免覆盖并发更新。同设备重试必须复用原 event_id。相同操作返回当前版本，不同操作复用同一编号会报冲突。未指定 event_id 时每次调用视为新事件。删除记录保留无正文的版本标记，离线缓存要等其上线才会清除。

## 检查范围

    py -3 -B tests/shared_tests.py -v
    py -3 -B tests/ink_compat.py "本机的原版 Nivea-Ink-Windows-Bridge.zip 路径"

第一组使用临时库测试识别文本进入待办意图、权限、重复操作、重启与断线、版本冲突、并发写入、导入导出及旧库兼容。第二组需已安装 icalendar、jsonschema 与时区数据。它核对原版发布包 SHA-256 后，只在临时目录加载原版解析、投影、校验和分帧模块。待办新建、完成、删除三个阶段均通过 ICS 读回、JSON 文件导入与 BLE 数据分帧重组检查。未建立 BLE 连接，未验证 H716 实屏展示或实机回传。
