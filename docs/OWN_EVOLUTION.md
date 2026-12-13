# 己方觉醒卡

适用于当前固定的 Null’s Royale 16.635.1 和 MuMu Android 12 x86_64。由玩家在游戏内把卡装备到觉醒槽。出牌仍由策略挑选手牌槽，再通过独立原生通道交给游戏解析当前形态。更新 Portable 后沿用当前 APK 和模型。

## 读取和执行

- 读取器只查询本地座位的战斗牌位和觉醒进度。战斗牌位的装备位区分「卡有觉醒版本」与「本局装备了觉醒」。进度和就绪阈值来自同一局、同一 tick 的客户端数据。读取失败会暂停依赖该状态的出牌。
- `hand_form` 和 `deck_form` 标记已装备的卡。`hand_ext` 为当前四张手牌与下一张提供「下次出牌是否觉醒」以及实际充能比例。决策次数和 ACK 不用于推算进度。
- 适配器核对卡牌和形态是否匹配随包的 16.635.1 目录。该路径覆盖具有已知形态、同费基础牌和现有位置掩码的觉醒牌。镜像的实际卡牌及费用需另行适配。
- 调度器提交前复核手牌槽与觉醒状态。装备牌的成功确认需要同一局中同时看到原生提交成功回执、手牌槽轮转和预期的进度变化。普通形态应增加一次充能，觉醒出牌应消耗满充能。`evolution_charge_confirmed` 和 `evolution_confirmed` 分别统计这两种结果。

## 原生布局与来源

进度向量源自固定 ClashMaster 快照的 `read_native_player_runtime`。Portable 使用当前引擎实际的卡牌选择及就绪检查来区分装备和充能，详情见代码。读取始终走外部进程的双读一致性检查，使用固定 Build ID 和指令指纹，原有采集和出牌协议继续沿用。[ClashMaster 固定快照](https://github.com/rajerthat1/ClashMaster/tree/22dbca03d429b0e4ed04de213d2207b1108d171f)

可用 `Observe-Online-AI.cmd` 观察手动训练局，或由用户启动 `Start-Online-AI.cmd` 验证自动出牌。查看该次 `runs` 目录中 `frames.jsonl` 的 `meta.evolution_runtime` 和 `events.jsonl` 的 `evolution_ready`，对照 `summary.json` 的动作确认统计。

## 验收和回退

训练营手动出牌观测到骑士的完整充能轮转，并用固定 checkpoint 离线回放了该场 218 帧。历史入口也已实测完整轮转。AI 自动打出两次普通骑士，随后在 tick 1974 选择满充能的骑士。历史客户端在 tick 1981 成功回执，tick 2004 的快照同时显示手牌轮转、充能归零和己方 `Knight_EV1` 上场。其余觉醒卡仍待逐卡联机验证。[训练营验证记录](evidence/own-evolution-validation.json)

本机当前保留的读取器与配套回退快照见 [目录维护与回退](DIRECTORY_MAINTENANCE.md#正式安装和本机回退)。
