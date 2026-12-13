# ClashMaster 只读采集与联机迁移

当前联机方案固定为 Null’s Royale 16.635.1。独立研究源码位于 `D:/src/ClashMaster`，参考提交为 [22dbca03d429b0e4ed04de213d2207b1108d171f](https://github.com/rajerthat1/ClashMaster/tree/22dbca03d429b0e4ed04de213d2207b1108d171f)。本目录维护只读移植代码，部署和推理依赖随包文件。相关移植代码沿用 [MIT 许可](ClashMaster-LICENSE.txt)。

## 当前采集链路

[读取器源码](../reader/tower_reader.c) 在外部进程读取固定引擎，约每 250 毫秒发布完整快照。采集前后核对场次、tick、对象集合和双读一致性。`NativeFrameDecoder` 生成 `Frame`，`CrRlPolicy` 将它转换为 `cr-rl-public` checkpoint 的 25 项输入。正式执行与只读观察共用原生终局。普通出牌和英雄技能共用独立原生通道。实现入口见 [开发指南](DEVELOPMENT.md)。

| 数据 | 当前范围 |
| --- | --- |
| 己方 | 牌组、手牌、下一张、圣水、觉醒装备与充能、英雄装备及技能状态 |
| 双方公开对象 | 角色、建筑、塔、投射物 type 10 与区域效果 type 22，保留对象身份、所有者、位置和可确认的血量 |
| 公开动态状态 | 相邻 tick 位移、部署剩余毫秒、护盾及 Buff；模型使用位移、部署计时和词表可表达的状态效果 |
| 对手形态 | 从公开对象识别已上场的觉醒和英雄形态；未公开的手牌、牌组和充能不采集 |
| 敌方技能耗水 | 根据可确认的公开 Buff、技能对象、变身或升级扣费，范围覆盖 26 张英雄；采样遗漏和归属不明的事件仍留未知 |

护盾数值、特殊塔进度和 Buff 剩余时间保留于观测。当前 checkpoint 使用状态组合特征，护盾数值和塔装填进度没有独立张量字段。敌方耗水估算使用厨师塔的公开烹饪进度，辅助区分英雄迷你皮卡的升级来源。`enemy_ability_cost.py` 按同一源 UID 和技能次数上限去重；首领刺客还核对连续两次效果启动的冷却间隔。

英雄迷你皮卡的同一敌方 UID 首次观察到最大生命值上升时，按 1 费计入。若对方带厨师塔，检查此前 3 秒内是否重置烹饪进度；授予目标是该单位或目标未知时暂缓归因，已知授予其他单位时仍可扣费。重置可能保留溢出进度。该窗口内缺少一致的厨师塔采样时同样暂缓归因。

位移取同场次相邻 50 毫秒的公开坐标差，部署计时来自实例。旧录像或缺少相邻采样时使用适配器的既有回退。2026-12-11 训练营的 228 帧共采得 1,730 条单位和建筑部署计时，其中 1,693 条取得了相邻 tick 位移。实际帧用固定模型回放核验。另有旧录像验证敌方英雄迷你皮卡扣 1 费。汇总见 [验证记录](../VALIDATION.json)。

## 独立观察与候选读取器

用户打开游戏、停在大厅并关闭正式 AI，运行 `Observe-Online-AI.cmd`。看到就绪后手动开局。该入口通过已配置的 ADB 启动只读读取器，无需 GameLink。独立终局通过 `firstlight-terminal/1` 绑定场次代次和最终 tick；离场早于终局时记录 `left_battle`，胜方保持未知。

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\Build-Reader.ps1 -TargetAbi x86_64
.\.venv\Scripts\python.exe -X utf8 .\run.py --observe --once --seconds 240 `
  --experimental-reader-manifest .\build\reader-x86_64\manifest.json
.\.venv\Scripts\python.exe -X utf8 .\tools\benchmark_reader.py --run .\runs\observe-某次记录
```

不指定实验清单时用 profile 选择随包读取器。输出保存于 `runs/`，保留原始采样和会话结果。设备操作仍由用户完成。

## 旧版实测基线

以下数值来自 2026-12-09 的阶段记录，覆盖当时的读取器和模型组合。

| 场景 | 样本与结果 |
| --- | --- |
| 旧版正式联机 `autoplay-20261209-005029` | 3,470 个采样间隔；设备 P50 251.084 ms、P95 251.680 ms；主机收到帧至决策 P95 125 ms |
| 首轮增强读取 `clashmaster-readonly-20261209-225112` | 596 帧、577 次决策；完整采样 P95 0.621 ms；暗王护盾、寒冰法师减速和毒药有公开样本 |
| 读取节奏复测 `clashmaster-cadence-20261209-225601` | 127 份完整快照，108 次决策；主机帧间隔 P95 250 ms；主机收到帧至决策 P95 276 ms |
| 独立入口 `standalone-validation-20261209-232542` | 连续两局共 378 帧、343 次决策，均采到终局；单局终局分别在最后完整帧之后 1 和 3 tick |

早期 Everlight 阶段的英雄和觉醒映射采用较旧词表，其逐卡范围仅用于理解历史证据。当前正式模型及卡牌表以 `profiles/nulls-16.635.1.json`、[己方英雄](OWN_HERO_FORMS.md) 和 [己方觉醒](OWN_EVOLUTION.md) 为准。

## 参考上游与版本迁移

| 上游定位 | 本地接入点 |
| --- | --- |
| `native_runner/probe/build_16_635_1_layout.h`、`docs/native/16.635.1/` | [构建指纹、ABI 和运行对象布局](NATIVE_LAYOUT.md) |
| `read_shield`、`read_native_type_three_state` | `reader/clashmaster_public.inc` |
| `read_battle_result` | `reader/clashmaster_result.inc` |
| `read_native_player_runtime`、`read_evolution_slot` | `reader/clashmaster_evolution.inc` 的己方牌位与进度 |
| `phase_runtime_layout.h` | `reader/public_motion.inc` 的实例部署计时和公开位移 |

[静态核对摘要](evidence/clashmaster-static-audit.json) 记录了 16.635.1 的 45 项函数偏移和指纹匹配。升级时逐项核对组件归属与真实变化，上游旧版 rich hooks 的存在不能证明在本引擎上可用。本目录的提交、确认和停止条件见[独立原生通道](INDEPENDENT_CHANNEL.md)。

