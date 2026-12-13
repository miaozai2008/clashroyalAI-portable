> 历史研究记录。原通道、安装器和测试脚本已退役，文中的命令仅供追溯。请按[现行开发指南](../DEVELOPMENT.md)操作。

# 无目标英雄技能通用化的早期验收

此页保留固定 Nulls 16.635.1 和 MuMu Android 12 x86_64 上的早期验收。弓箭女皇、黄金圣骑、武僧均完成程序部署与技能的受控真局验证（owner=1），小王子沿用既有真局基线及通用化离线回归。当前正式范围另见 [己方英雄](../OWN_HERO_FORMS.md)。[早期实测证据](../evidence/hero-generalization-validation.json)

后续已加入威猛矿工的部署、换路技能与独立建筑炸弹，见 [MIGHTY_MINER.md](MIGHTY_MINER.md)。

## 身份与启用范围

`profiles/heroes-16.635.1.json` 是唯一的卡牌、技能、技能来源角色与公开角色 ID 表。小王子的护卫仍是公开角色，但不是技能来源。Python 直接读取该表；`tools/generate_hero_registry.py` 生成 `reader/hero_registry.h`，原生读取器与伴随库共用它。两份构建脚本先检查生成文件是否过期。

| 卡牌 | ID | 来源角色 ID | 技能 |
| --- | --- | --- | --- |
| 威猛矿工 | 26000065 | 34000077 | MightyMinerLaneSwitch |
| 弓箭女皇 | 26000072 | 34000093 | ArcherQueenRapid |
| 黄金圣骑 | 26000074 | 34000092 | GoldenKnightChain |
| 武僧 | 26000077 | 34000098 | Deflect |
| 小王子 | 26000093 | 2349794045 | ChampGuardianAbility |

黄金圣骑施放后可保持原生状态 7（active）且次数为 0，不能只等待 exhausted 状态才确认；这一情况已在真实记录中复现，并用于修正确认逻辑。

登记身份不等于允许正式运行。正式允许集合是已验证登记项、profile `supported_cards` 和原生协商集合三者的交集。候选卡牌只允许用户主动启动带 `--research` 的单次验证脚本。旧 `lp-ability-1` 伴随库只能协商小王子；新库为 `champion-ability-2`，必须返回完整卡牌集合和一致的身份表摘要。摘要不包含后续增加的验证标记。

## 共用数据与执行链路

根读取器在每份一致快照中按卡牌和公开角色 ID 识别己方技能来源，核对所属玩家、存活、控制器指纹、控制器归属、来源编号和技能数据指针，读取真实费用、次数、冷却和状态。原始帧、模型转换和发送前复核都使用同一登记表。来源缺血量、状态未知、跨局、过期或身份冲突时暂停动作，不填默认技能状态。

`apply_hero_runtime` 将每个来源自己的技能状态放入模型契约；V4 的词表和卡牌技能声明必须精确匹配。原模型和确定性策略不变；存在技能候选不表示模型会选择它。

普通部署继续走原 RoyaleBot 卡牌接口，按手牌变化确认。技能请求绑定 session、battle、owner、source UID、card、ability、controller、tick，原生游戏线程再次核对后使用既有类型 189 命令。费用读取实际值，不按卡名推定。取消、去重、过期、资源、失败暂停和终局保护保持生效。

当前登记的五张卡在固定版本中采用有限次数契约。技能成功要求原生 ACK 加上同一局、同一来源、同一卡牌/技能/控制器的次数下降及 exhausted / active 状态。手牌变化、费用不足、冷却变化和来源消失都不确认成功。将来如增加可重复使用技能，需要单独验证其成功判据，不能套用本轮规则。

## 用户操作与单次验证

当前正式包通过 `tools/Install-Game.ps1` 安装到 config 指定的设备。安装后用户手动打开游戏、换牌组、进入训练营。单次测试入口如下。

- `tools/hero-tests/Test-MightyMiner-Flow.cmd`
- `tools/hero-tests/Test-ArcherQueen-Flow.cmd`
- `tools/hero-tests/Test-GoldenKnight-Flow.cmd`
- `tools/hero-tests/Test-Monk-Flow.cmd`
- `tools/hero-tests/Test-LittlePrince-Flow.cmd`（迁移至统一测试目录）

每次只部署选定英雄一次并请求一次技能；英雄不在手牌时由用户手动轮牌。程序出手后停止手动出牌且不手动按技能，直到验证完成。脚本不决定下一局、不重试失败、不接管其余卡牌。标准 AI 入口仍是 `Start-Online-AI.cmd`。

## 后续新增英雄

先核对固定版本与现有模型中的身份、技能词表、无目标声明和真实状态布局，再增加登记项并生成 C 表。先只读采集，再显式单次部署/技能验证，核对原生回执和状态变化，记录聚合证据后才加入正式允许集合。涉及多实体、灵魂/充能、形态变化、目标选择或其他控制器布局时增加独立适配规则。

本轮复用了项目内已有 Capstone、ELF 解析器和编译工具，没有安装新反编译工具。签名材料、工具缓存和原始对局日志仍不导出；摘要证据位于 `docs/evidence/`。修改后必须运行 pytest、刷新迁移清单，并验证新导出目录能离线加载模型。
