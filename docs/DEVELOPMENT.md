# 联机方案开发指南

部署和日常启动见 [异地部署指南](DEPLOYMENT.md)。下面以当前随包的 Null’s Royale 16.635.1、MuMu Android 12 x86_64、Python 3.12 x64 和 `cr-rl-public` 为准。

## 运行链路

读取器在发布对局前检查模式、本人座位和开局时钟。模式 4 也可能出现在观战中，不能独立证明本人参战。回放、无本人座位或首次接入已到第 90 刻的场次仅发出 `view_mode` 等待事件，不能触发推理或计入单局配额。切换时清空旧状态和时钟。参见[回放、观战与训练营连续切换验收](evidence/player-view-gate.json)。

```text
config.json → run.py
  只读采集 → reader/tower_reader.c → app/tower_telemetry.py → app/native_frames.py
  策略推理 → app/cr_rl_adapter.py → vendor/cr-rl-public → 固定 checkpoint
  动作调度 → app/execution.py
    出牌和技能 → native_channel/training.py → link.py → 游戏内 liblocalplay.so
    回执 → 逐请求核对 → 读取器确认手牌轮转、觉醒、部署或技能状态变化
```

正式执行和只读观察都通过采集器读取原生终局。只读观察不建立执行连接。正式入口只接受 profile 指定的独立 APK，校验安装包、进程、引擎及注册表。状态机以已确认的终局或离场为换局边界。

见[独立原生通道](INDEPENDENT_CHANNEL.md)。`native_channel/rotation.py` 由执行器与离线审计共用。检查事件时应同时核对场次和请求编号，每局重新编号。

| 要修改的地方 | 当前入口 | 回归或实测记录 |
| --- | --- | --- |
| 机器路径、安装与设备检查 | `config.json`、`profiles/nulls-16.635.1.json`、`tools/Launch.ps1`、`app/preflight.py` | `tests/test_portable_config.py`、孤立目录加载 |
| 只读状态、场次与结算 | `reader/fast_state.inc`、`app/native_frames.py`、`app/tower_telemetry.py` | `tests/test_native_frames.py`、`tests/test_observe_online.py`、[原生布局](NATIVE_LAYOUT.md) |
| 公开对象、位移或敌方技能耗水 | `reader/clashmaster_public.inc`、`reader/public_motion.inc`、`app/enemy_ability_cost.py`、`app/cr_rl_adapter.py` | `tests/test_public_battle_inputs.py`、[采集范围与历史基线](CLASHMASTER_READER_MIGRATION.md) |
| 己方觉醒槽、进度和轮转 | `reader/clashmaster_evolution.inc`、`app/evolution_runtime.py`、`app/execution.py` | `tests/test_own_evolution.py`、[己方觉醒](OWN_EVOLUTION.md) |
| 英雄装备、载体与无目标技能 | `profiles/heroes-16.635.1.json`、`app/hero_execution.py`、`native_channel/actions.inc` | `tests/test_generic_heroes.py`、`tests/test_special_heroes.py`、[英雄范围](OWN_HERO_FORMS.md) |
| 模型输入、候选和 WAIT | `CrRlPolicy.step`、`vendor/cr-rl-public/cr_ai/env/` | `tests/test_cr_rl_adapter.py`、[已知问题](KNOWN_ISSUES.md) |
| APK 身份、签名与原生构建 | `game/training.json`、`native_channel/build.py`、`native_channel/extension.cpp` | `tests/test_native_packaging.py`、[重建](INDEPENDENT_CHANNEL.md#实现和重建) |

## 数据与验证约定

- 逻辑每 tick 为 50 毫秒。完整采集约每 5 tick，位移有相邻 tick 的独立采样。主机接收时钟与设备 `sample_ns` 分属不同时间基准。
- 原生坐标每格 1000 单位，场地 18×32 格。适配器按模型视角转换。圣水原始 10000 为 1 费，`Frame.elixir_milli` 则以 1000 表示 1 费。
- 单位 UID、角色数据 ID 和可出牌 ID 分开保留。同一 UID 可以改变形态，召唤物按自己的真实身份处理。未知值有独立语义，特征缺失时只能使用已定义的模型回退。
- 己方私有牌组、手牌、圣水和技能状态须与场次、座位和快照对齐。对手输入限于公开对象和由公开事件推导的估算。旧日志缺少新可选字段时仍须可读。
- 新的原生字段先核对构建指纹、对象归属、边界与变化过程，再验证 `Frame` 和真实模型张量。仅在日志里看见字段不足以确认模型使用了它。
- 变更英雄登记表后运行 `tools/generate_hero_registry.py`。原生读写两端共用生成表。技能通道核对协议、注册摘要、场次、座位、源 UID、控制器及费用，ACK 后另查技能次数或已登记的形态转换。
- 游戏内操作交给用户。测试实验读取器时由用户手动开局，正式启动从 profile 恢复随包读取器。

## 本地构建与只读验收

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\Build-Reader.ps1 -TargetAbi x86_64
.\.venv\Scripts\python.exe -X utf8 .\run.py --observe --once --seconds 240 `
  --experimental-reader-manifest .\build\reader-x86_64\manifest.json
```

构建写入 `build/`，正式读取器在 `bin/readers/`。本机现有工具链、候选产物与历史验证材料见 [目录维护与回退](DIRECTORY_MAINTENANCE.md)。单次英雄技能工具见 [操作说明](INDEPENDENT_CHANNEL.md#操作顺序)，由用户显式启动。

## 运行日志与离线复现

| 记录 | 用途 |
| --- | --- |
| `events.jsonl` | 决策、提交、回执、遥测等待和场次结果 |
| `frames.jsonl` | 策略可用的帧，已移除对手私有字段 |
| `towers.jsonl` | 原始公开采样、塔状态、完整帧与场次 |
| `matches.json` / `summary.json` | 各局结果、错误和动作计数 |

```powershell
.\.venv\Scripts\python.exe .\tools\audit_independent.py .\runs\independent-某次运行
```

复现时按场次和记录顺序对齐原始帧、决策与动作。正式执行先等待绑定，待确认动作会阻止后续模型决策。WAIT、发送、原生回执和观测确认分别计数。旧日志仍可用 `tools/inspect_run.py` 与 `tools/audit_play_feedback.py` 分析。

## 交付检查与导出

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q
.\.venv\Scripts\python.exe -B -X utf8 .\tools\Update-Manifest.py
.\.venv\Scripts\python.exe -B -X utf8 .\run.py --verify-bundle --check
```

改动迁移内容后，另在独立目录以 `python -I run.py --verify-bundle --check` 加载模型。原生或游戏端换版还要同步校验 profile、读取器清单和实测范围。汇总证据放在 [VALIDATION.json](../VALIDATION.json) 与 `docs/evidence/`。本机工具链、运行日志及恢复材料由 [导出清单](../bundle-manifest.json) 排除。

只迁移运行环境时，生成最小部署 ZIP。目标文件须是新文件。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 .\tools\Export-Deployment.py D:/src/clashroyalAI-portable-deploy.zip
```

此脚本按运行清单打包，包含自动出牌、只读观察、模型和 profile 当前指向的正式读取器及 APK。配置模板使用示例设备地址。部署包排除候选二进制、构建工具、JNI 基础 APK、机器配置、原始日志和恢复资料。解压后在独立目录验证完整性和模型。换机继续开发时，用以下命令导出包含源码、测试、文档与重建工具的目录。

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\Export-Portable.ps1 -Destination E:/clashroyalAI-portable-dev
```

开发导出目的地也须是新目录。构建工具链绝对路径在目标机重新配置。APK 与模型仅供个人迁移使用。
