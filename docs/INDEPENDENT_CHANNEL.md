# 独立原生执行通道

这是 Null’s Royale 16.635.1 的正式执行通道。连续模式等待用户手动开局。训练营是已实测的环境，通道无法区分所有本人参战的模式，切换模式前请停止 AI。

## 本机验收

2026-12-13，用户报告无 Play Review 修复的实验版通过测试。该包已原样转为正式版，详见[构建记录](../game/training.json)。已安装该版本时无需重装，直接使用根目录入口。下列逐动作记录来自更早的验收，不能视为新版逐项复测。

2026-12-12 至 13 日在 MuMu Android 12 x86_64 上使用第四版测试包，详见[验收记录](evidence/independent-training.json)。全程由用户操作模拟器。

- 只校验一局共 244 帧，牌组中的 8 张牌和英雄冰法的就绪技能均获原生校验通过。54 次检查中 53 次通过，1 次因圣水不足被拒绝，实际提交 0 次。成功读到终局。
- 单次实出测试中，第 206 刻的模型请求指定迫击炮，第 207 刻收到客户端提交成功回执，第 231 刻确认。请求和新建筑的实际世界坐标均为 (15500, 19500)。手牌和轮转队列完全符合预期，觉醒充能从 0 增至 1。此例只证明该次落点。

- 首次连续出牌在第 4 张牌的确认阶段中断。读取器观测到同一场次的时钟由 667 回到 659 后再到 668，因而增加了场次编号。旧程序报告 4 次提交、3 次确认并停止。修复后离线重放同一段记录，在模拟的原生场次复核通过后可于第 668 刻确认第 4 张牌，无重复发送。
- 修复后完整训练局记录 183 帧和 149 次策略决策。4 次出牌均取得原生回执和轮转确认，其中 2 次觉醒充能也符合预期。第 916 刻收到终局，胜方为己方。此局没有发生时钟回退。
- 单次技能测试由用户手动部署英雄冰法，独立通道只提交一次技能。第 189 刻收到成功回执，第 214 刻核对同一实体、同一控制器的技能次数由 1 降至 0，阶段进入 active。其余 25 张英雄尚未在此独立通道逐卡实测。原通道的实测范围不能直接沿用。

可在项目根目录用 `.venv\Scripts\python.exe -B -X utf8 tools/audit_independent.py runs/independent-20261212-191055` 离线核对单次实出记录。参数也可以换成其他完整运行目录。工具将发送记录、回执、手牌和牌序逐次关联，未确认的动作单独保留。

## 操作顺序

请在开局前启动。大厅、观战和回放不计入局数，等待期间不建立对局绑定、不推理、不提交普通牌或技能。默认每局 480 秒从识别本人对局开始计算，局间等待不计时。手动指定的 `--seconds` 是包含等待在内的总时限。读取器需要在第 90 刻前看到本人入场，错过开局会继续等下一局。

1. 关闭 AI 和游戏。由用户运行 [Install-Training.cmd](../native_channel/Install-Training.cmd)，确认窗口中的设备是 config.json 所选设备。它只做覆盖安装，不卸载、不清数据。打开游戏，停在大厅。
2. 在大厅运行 [Check-Training.cmd](../native_channel/Check-Training.cmd)，看到已连接后再手动开始训练营。此连接只检查手牌和技能描述，游戏端不会走到提交步骤。可以手动出牌。模型为 WAIT 时，检查器也会逐项验证付得起费用的手牌和就绪技能，日志带有 test 标记。检查用的固定坐标仅占位，不能证明落点合法。
3. 确认日志中有 bound 与 checked。若失败，先看窗口末尾的错误和 runs/independent-startup.log。[Diagnose.cmd](../native_channel/Diagnose.cmd) 只读当前进程的 LocalPlay 日志、两个库的加载情况和本地监听状态。无需重装或重置账号来重复诊断。
4. 上一步通过后，结束上一局或用 [Stop-Online-AI.cmd](../Stop-Online-AI.cmd) 停止程序。在大厅运行 [Test-One.cmd](../native_channel/Test-One.cmd)，再进训练营。它最多向游戏提交一次模型动作。请勿同时手动出牌。只有出现 native_ack 成功和后续 confirmed 才是一次完整验证。模型全程等待时不会强制出牌。
5. 使用 [Start-Training.cmd](../native_channel/Start-Training.cmd) 或根目录启动脚本。正常结算或退出对局后，程序写入本局统计，清空待发动作并重新握手。看到“等待你手动开始下一局”后可以继续开局。程序不会点击结算或自动匹配。用 [Stop-Online-AI.cmd](../Stop-Online-AI.cmd) 或 Ctrl+C 退出。只想运行一局可用 `.venv\Scripts\python.exe run.py --play --once`。只校验、单次出牌和单次技能测试保持原有退出行为。
6. [Check-Device.cmd](../Check-Device.cmd) 只做校验和握手。根目录和训练入口共用 `profiles/nulls-16.635.1.json` 的 `prepared_apk_sha256`。未知版本及旧包均停止，避免连接到错误的进程。

## 证据层次

单独验证技能可使用 [Test-Skill.cmd](../native_channel/Test-Skill.cmd)。在训练营手动部署一名英雄，留足技能费用。此模式禁用模型出牌。只有在场上存在唯一已绑定的己方技能来源且技能就绪时，才尝试一次技能，随后等待同源状态确认。请勿与其他入口同时运行。

日志位于 runs/independent-时间。events.jsonl 记录握手后的运行状态、决策和回执，towers.jsonl 与 frames.jsonl 保存读取器输入和脱敏帧，summary.json 保存终局和统计。启动阶段失败时可能只有空文件。

| 事件 | 证明范围 |
| --- | --- |
| connected | 设备、安装包、进程、引擎、英雄登记表、通道模式和读取器已核对 |
| bound | 游戏线程与读取器处于同一场次、同一座位，时钟在允许窗口内 |
| validation / checked | 描述、费用、身份通过原生检查。没有提交命令 |
| sent | 电脑端开始尝试发送，回执可能丢失 |
| native_ack / submitted | 本局游戏客户端的原生提交函数返回接受。不能据此认定服务端已生效 |
| confirmed | 读取器观察到相符的完整手牌与牌序轮转，或同源技能次数变化、已知变身。英雄形态另验部署，觉醒另验充能变化 |
| match_end | 仅采用本局读取器的原生终局。缺失时保留未知 |

选牌使用当前槽位和模型给出的世界坐标，保留格内偏移。游戏端会核对己方卡牌、装备、费用和圣水。技能只允许登记的无目标动作，核对己方实体、控制器和可用次数。一个连接只允许一种模式，同一时刻只有一条待确认动作。`confirmed.source` 只对技能记录来源 UID，普通牌和英雄部署均为 `None`。连续三次拒绝后暂停。未知回执、超时或轮转不符直接停止。

当读取器短暂回退并增加场次编号时，立即清空未发送的动作，不使用回退帧。只有相邻编号、同一对局标识、同一座位与牌组、0.7 秒内恢复前进且与上次完整帧相差不超过 14 刻，才向游戏线程再次申请绑定。游戏端的场次代次也必须保持一致。已提交动作只等状态确认，不重发。未经终局或离场确认的异常换局仍会停止。

## 实现和重建

[主机入口](../native_channel/training.py) 复用独立观察器、模型和动作队列。[通信层](../native_channel/link.py) 使用动态本机 ADB 转发，结束时移除本次转发。[游戏组件](../native_channel/extension.cpp) 只接受本机 Android shell 或 root 的连接，协议只定义场次绑定、普通牌、技能。仅使用可信的本机 ADB 环境。

[构建器](../native_channel/build.py) 沿用已验收的单 DEX 启动代码，重建时仅替换本项目原生库，再对齐和签名。不会添加 Play Review、额外 DEX 或 AAR。加载器预期的文件名仍为 `libroyalebot.so`，实际库为 `liblocalplay.so`。签名别名沿用本机历史配置。

只编译库时可以用 `--engine-apk` 指定本人持有的原始 16.635.1 APK，构建器校验引擎指纹。完整签名重建使用本机 `game/training.apk` 中已验证的启动代码和本机签名材料。仅有原版 APK 和公开源码还不能生成这份启动代码。无需保留带修复的旧 APK。

构建依赖本机同级目录 ClashMaster 的固定源码 22dbca03d429b0e4ed04de213d2207b1108d171f，按文件哈希锁定。只编译战斗更新回调相关片段，许可见 [ClashMaster MIT](ClashMaster-LICENSE.txt)。联机版使用战斗控制器更新回调，并从联机客户端核对普通牌与英雄技能共用的命令上下文。上游回放的单步推进与解析器上下文不适用于本机联机对局。不运行上游离线流程。英雄表、随包读取器和模型继续按现有配置校验。

在 `config.json` 的 `build` 下配置 NDK r27d 根目录 `ndk`。签名还需配置 Java 17 可执行文件 `java`、Android build-tools 37 目录 `build_tools` 和本机签名材料。下列命令依次用于编译、可选的本机签名及正式包离线检查。构建输出默认写到 `build/localplay/`，有同名 APK 时需指定新的 `--out` 目录。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 native_channel/build.py --engine-apk private/source/nulls-royale-16.635.1-original.apk
.\.venv\Scripts\python.exe -B -X utf8 native_channel/build.py --sign-local
powershell.exe -NoProfile -ExecutionPolicy Bypass -File native_channel/Run.ps1 -Mode offline
```

正式包只从 `game/` 加载。构建记录中的安装和实测标记是构建时快照。验收依据见上方实测记录。新构建不会自动替换正式版，需要单独验收并同步更新 APK、构建记录、profile 和文件清单。
