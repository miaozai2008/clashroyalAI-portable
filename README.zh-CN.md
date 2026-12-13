# clashroyalAI-portable

[English](README.md) · **简体中文**

把你自己的皇室战争 AI 接入 **Null’s Royale 16.635.1**。Android 端的只读采集器获取战场状态，电脑上的 Python 策略决定下一步动作，游戏内的原生组件负责提交。随后，采集器会核对战场上实际发生的变化。

项目提供了一个基于 [cr-rl-public](https://github.com/Superbaaaaber/cr-rl-public) 的 PPO 策略示例，使用 CPU 推理。你可以只记录 AI 的决策，也可以手动开局后让 AI 出牌。要接入其他模型，可以[替换策略适配层](#接入自己的-ai)，复用现有的采集、执行和确认逻辑。

> **公开源码不包含游戏 APK、模型权重或签名密钥。** 克隆仓库后可以查看接口和实现。运行参考方案还需要[本地文件和配套环境](#本地文件与兼容性)。项目仅针对指定版本的 Null’s Royale，不支持 Supercell 官方服务器。

## AI 能看到什么

采集器通常每 5 个游戏刻输出一份完整状态，间隔约 **250 毫秒**。在一次连续多局的记录中，按读取器场次编号分组统计了 4,577 个相邻完整帧间隔，平均为 **245 毫秒**。这个数字只反映采集频率。模型推理、动作提交和确认各自需要时间。

| 输入 | 可获取的信息 |
| --- | --- |
| 己方卡牌 | 牌组、四个手牌槽、下一张牌、轮转顺序、当前圣水 |
| 觉醒和英雄 | 已装备的形态、觉醒充能进度、技能来源实体、可用状态、费用、剩余次数和冷却时间 |
| 双方公开战场 | 部队、建筑、防御塔、投射物和区域效果，以及可确认的实体编号、归属、位置和血量 |
| 运动和状态 | 相邻游戏刻的位移、剩余部署时间、护盾、增益与减益效果、特殊塔兵的进度 |
| 对手估算 | 已公开的出牌、上场的觉醒与英雄形态、可能的牌序，以及根据自然回复、公开出牌、技能效果和圣水收集器产出估算的圣水 |
| 对局进程 | 本人座位、战斗时钟、皇冠数，以及可获取的原生结算结果 |

采集器不读取对手的私有手牌、牌组或圣水。短暂效果可能落在两次采样之间，因此估算值会有偏差。参考模型只使用部分观测字段，例如采集器保留了护盾数值和塔兵装填进度，当前模型没有为它们设置独立的输入字段。

## 如何执行和确认动作

- **识别本人对局。** 同时检查模式、本人座位和开局时钟。大厅、回放和观战期间暂停推理与出牌。第一次识别到对局时若已到第 90 个游戏刻，AI 会等待下一局。
- **精确放牌。** 策略选择手牌槽、目标格子和可选的格内偏移。原生通道按每格 1,000 个坐标单位保留偏移，提交前复核卡牌、形态、费用和当前圣水。
- **英雄技能。** 登记表覆盖 18 张英雄形态和 8 张直接英雄的无目标技能。多个同卡英雄同时存活时，只允许最后部署且绑定控制器的实例发动技能，其他实例仍保留在观测中。不同英雄的实测覆盖程度有所不同。
- **确认动作结果。** `native_ack` 成功表示客户端接受了请求。出牌后还要看到手牌与牌序完整轮转，觉醒牌和英雄形态还要核对充能或部署证据。发动技能后要看到同一来源的次数变化或已登记的变身，满足条件才记录 `confirmed`。
- **连续对局。** 同一时间最多有一个动作等待确认。结果不确定时不自动重发。收到正常结算帧或确认离场后，程序清空旧会话，等待手动开始下一局。异常换局或较大的时钟回退仍可能导致程序停止。

一次迫击炮实测中，模型在第 206 刻请求放到世界坐标 `(15500, 19500)`，客户端在第 207 刻接受了请求。到第 231 刻，采集器在该坐标看到了新建筑，同时确认了手牌轮转和觉醒充能变化。详见[验收记录](docs/evidence/independent-training.json)。

## 接入自己的 AI

策略输入是结构化的 `Frame`，输出是一组 `ActionV1` 动作。当前程序直接创建参考策略，换用其他 AI 需要修改适配代码。

1. 阅读[帧解码器](app/native_frames.py)和[动作定义](app/contracts.py)。策略可以等待、出牌或发动技能。处理观测时要区分未知值和零。
2. 参考 [CrRlPolicy](app/cr_rl_adapter.py) 编写适配器。[Observer](app/observe_online.py) 每局创建策略，传入公开战斗事件，并从 `step(frame)` 的返回值读取 `decision.decoded.actions`。同时按新模型的格式和身份调整加载流程及[启动检查](app/preflight.py)。
3. 先用只读观察模式核对决策日志，再接入实际执行。继续由[动作调度器](app/execution.py)和[原生通道驱动](native_channel/training.py)检查帧时效、场次归属、提交回执和执行结果。

## 本地文件与兼容性

| 组件 | 已测试的配置 |
| --- | --- |
| 电脑 | Windows x64、Python 3.12 x64、CPU 推理 |
| 模拟器 | MuMu，Android 12 x86_64，支持 ARM64 转译，启用 root 和 ADB，未安装 Play 商店 |
| 游戏 | Null’s Royale 16.635.1，包名 `nullsroyale.rel.free` |
| 参考模型权重 | `models/ppo_step724051358.pt` |
| 执行组件 | 在本地准备并签名、包含独立原生通道的 `game/training.apk` |

**未经修改的原始 APK 的 SHA-256**

```text
528e99e3f9e006d07e0ea442579a3712cd0e5c33f9811275bf8afe3d3fa352ac
```

这是制作实测版本时使用的原始安装包的哈希。[版本配置](profiles/nulls-16.635.1.json)另行校验**改装后的正式 APK**、游戏引擎、采集器和模型权重。原始 APK 可用于编译原生库。完整签名重建仍需要已验证的启动代码和匹配的签名材料，仅凭公开源码和原始 APK 还不能重建正式签名包。

其他游戏版本、其他模拟器和 ARM64 真机尚未验证。只修改哈希无法保证兼容。

## 运行完整的本地环境

以下步骤适用于已备齐上述本地文件、配套采集器、静态数据和 ADB 的环境。`Setup.cmd` 会安装 Python 依赖并执行离线检查，不会下载缺失的游戏或权重。

1. 运行 [Setup.cmd](Setup.cmd)。在新建的 `config.json` 中，把 `device.serial` 改成模拟器实际显示的 ADB 地址。配置示例见 [config.example.json](config.example.json)。
2. 已安装匹配的正式包可跳过安装。否则先阅读[部署指南](docs/DEPLOYMENT.md)，再使用 [Install-Game.ps1](tools/Install-Game.ps1) 向配置指定的设备安装。脚本不会卸载游戏或清除数据。
3. 手动打开游戏，停在大厅，运行 [Check-Device.cmd](Check-Device.cmd) 做只读检查。接着选择下方一种运行模式，等程序连接后再手动进入训练营。

| 入口 | 行为 |
| --- | --- |
| [Observe-Online-AI.cmd](Observe-Online-AI.cmd) | 采集状态并记录策略决策，不提交动作 |
| [Start-Online-AI.cmd](Start-Online-AI.cmd) | 执行并确认动作，支持连续接管手动开始的多局对战 |
| [Stop-Online-AI.cmd](Stop-Online-AI.cmd) | 请求停止程序，也可在运行窗口按 Ctrl+C |

**切换到其他对战模式前请先停止 AI。** 程序能区分本人参战和观看对局，但无法可靠判断本人参加的对局是否属于训练营。程序不会操作菜单或自动匹配。

`runs/` 下的日志包含决策、回执、脱敏帧、采集器原始记录和对局摘要。可以在本地环境中执行以下检查，无需连接模拟器。

```powershell
.\.venv\Scripts\python.exe -I -B -X utf8 .\run.py --check
# 安装开发依赖后运行测试
.\.venv\Scripts\python.exe -B -m pytest -q
```

## 技术文档

[部署指南](docs/DEPLOYMENT.md) · [开发指南](docs/DEVELOPMENT.md) · [状态采集](docs/CLASHMASTER_READER_MIGRATION.md) · [原生执行通道](docs/INDEPENDENT_CHANNEL.md) · [英雄控制](docs/HERO_IMPLEMENTATION.md) · [己方觉醒](docs/OWN_EVOLUTION.md) · [已知问题](docs/KNOWN_ISSUES.md) · [验收记录](VALIDATION.json)

## 致谢与许可

- Raj Kashyap 的 [ClashMaster](https://github.com/rajerthat1/ClashMaster) 提供了状态采集、战斗更新回调和静态数据方面的基础。
- zhangjianingmartin 的 [cr-rl-public](https://github.com/Superbaaaaber/cr-rl-public) 提供了参考策略、模型结构及特征提取实现。
- RoyaleGym 贡献者的 [RoyaleViser](https://github.com/RoyaleGym/RoyaleViser) 提供了战斗帧结构和卡牌映射。
- [RoyaleBot](https://github.com/RoyaleGym/RoyaleBot) 为早期接入研究提供了参考，当前版本使用独立执行通道。

项目原创代码按 [Apache-2.0](LICENSE) 发布。第三方组件沿用各自的许可，作者和上游版本见 [NOTICE](NOTICE)。本项目的许可证不授予游戏资源、商标或另行取得的模型权重的使用权。

本项目独立开发，与 Supercell 无关。我们倡导非商业研究，不鼓励在官方服务器上使用。这些倡议不构成额外许可限制。本机部署包和开发导出可能包含游戏与权重，未公开上传。
