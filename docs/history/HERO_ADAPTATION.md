> 历史研究记录。原通道、安装器和测试脚本已退役，文中的命令仅供追溯。请按[现行开发指南](../DEVELOPMENT.md)操作。

# 小王子适配历史开发记录（2026-12-08）

**本页以下内容保留开发过程中的阶段性状态，其中“尚未启用/待验证”等描述属于当时记录。2026-12-09 已完成程序部署和技能的受控实测并接入正式入口，当前结论、运行与回退方式以 [HERO_IMPLEMENTATION.md](../HERO_IMPLEMENTATION.md) 为准。** 第一版研究日志中的 `raw_max_charges` 实为 `+0x7c` 未确认字段，后续已更名 `raw_7c`，不能把它当最大次数。

目标是小王子的正常部署与 AI 主动施放技能。现阶段完成模型输入适配与手动对局取证，**尚未完成线上自动技能执行**。保持联机方案、既有模型、250 ms 真实输入及出牌保护；持续 WAIT 问题仍暂缓处理。

用户已确认继续开发独立原生扩展。现已产出同签名的只读研究 APK，正在安排设备验收；它尚不执行技能。研究格式与模型技能契约分开，不能把未验证的原始字段直接接成正式动作。

历史只读、技能开发包及旧启动器已清理。以下命令只记录当时的研究过程。当前正式安装以 profile 和 `tools/Install-Game.ps1` 为准，验证另打包的候选时使用 `tools/Install-HeroResearch.ps1`。本机现有 NDK 与其它构建依赖见 [目录维护与回退](../DIRECTORY_MAINTENANCE.md)。

## 已完成与实测事实

用户在配置指定的 MuMu Android 12 / Nulls 16.635.1 中手动进入训练营、部署小王子并成功施放技能。只读采集器没有发送动作。小王子与护卫推倒国王塔结束对局，未完成死亡后再次部署测试。

| 对象/动作 | 当前固定版本的实际记录 |
| --- | --- |
| 小王子卡牌 | `26000093 / LittlePrince`，模型部署消耗 3 费 |
| 小王子角色 | `2349794045 / LittlePrince`，LogicData 类型 34 |
| 护卫角色 | `996533940 / ChampionGuard`，LogicData 类型 34 |
| 小王子主动技能 | 模型词表 `ChampGuardianAbility`，静态消耗 3 费 |
| 普通部署 | 原生命令类型 153，vtable `libg+0x1a29748`；tick 174 的手动提交成功 |
| 技能施放 | 原生命令类型 189，vtable `libg+0x1a29bc8`；tick 291 的手动提交成功 |
| 护卫出现 | 完整快照在 tick 330 首次记录；采样间隔不等于精确生成时刻 |

两种角色的原始 `card_id` 都是 `26000093`，但角色 ID 不同。必须保留各自的模型 archetype，技能来源只能是存活的己方小王子。不能因为护卫共享卡牌 ID，就给护卫添加技能按钮。该版本的角色 ID 超过 32 位有符号整数范围，不能强行按 `34000000 + index` 重建。

本次只观测到己方座位 1 的真实对局；双座位已用合成夹具测试。模型词表检查及合成状态测试证明技能候选进入真实 Everlight 张量，不代表模型实战中一定选择施放，更不证明当前探针能执行。

完整记录留在本机 `runs/hero-trace-20261208-224637/`，不随迁移导出。可迁移的无账号聚合证据在 [little-prince-research.json](../evidence/little-prince-research.json)。

## 代码入口与保护

- `app/hero_abilities.py`：精确技能状态转为 `AbilityRuntimeStateV1`、己方 player/entity 的 provenance 和技能合法动作来源。未知冷却、次数、总冷却仍为 `None`；未知可用性不进入候选。
- `FirstLightBridge(little_prince_research=True)`：供离线研究显式使用；对小王子和护卫检查角色身份。`make_observation` 在此模式要求匹配当前帧、场次和座位的技能遥测。
- 默认桥接拒绝己方小王子牌组；`play_online.py` 仍拒绝英雄牌组，`play_request` 仍拒绝技能动作。没有添加线上启用参数。
- profile 中 `hero_ability_state` / `activate_ability` 仍为 `false`。旧读取器、APK、模型与普通牌组执行器没有换版。
- `tests/test_hero_abilities.py`：真实模型的技能候选及小王子/护卫区分；过期、跨局、归属、死亡、缺失/重复对象、无效控制器、费用不足及未知值保护。

当前设计的遥测契约是 `firstlight-abilities/1`，**随包读取器尚不输出此格式**。它只作为下一阶段原生扩展的开发接口与合成测试输入：

```json
{
  "schema": "firstlight-abilities/1",
  "battle": "与当前 native_battle 完全一致的场次标识",
  "owner": 1,
  "frame_tick": 200,
  "sample_tick": 200,
  "states": [{
    "source_entity": 5000006,
    "source_card_id": 26000093,
    "ability_id": "ChampGuardianAbility",
    "controller_slot": 0,
    "phase": "ready",
    "elixir_cost": 3,
    "available": true,
    "charges": 1,
    "remaining_cooldown_ms": null
  }]
}
```

状态最多允许早 2 tick；`battle`、owner、实体 UID、角色 ID、技能 ID 和控制器必须一致。空 `states` 只有在当前帧确实没有存活己方小王子时才成立。没有把 RoyaleViser 的空 `abilities` 列表解释为“技能不可用”；当前探针没有提供该列表。

## 原生扩展的研究起点

当前目录和上游项目没有可修改的游戏端探针源码（用户亦确认未提供），需要自行维护独立原生扩展或等待新的上游技能接口。不能给 PC 端增加一个 `send` 就宣称原生已经支持。

### 独立扩展的当前实现

`reader/hero_probe.c` 已编译为 ARM64 伴随库。研究 APK 把原 `libroyalebot.so` 按原字节保存为 `libroyalebot_base.so`；新库以原文件名载入，委托原探针的 `JNI_OnLoad`，然后复用其带指纹检查的 hook 安装器拦截游戏线程的 `act::pump`。普通出牌仍先进入原函数。

新库使用独立 SONAME `libfirstlight_hero.so`，仅导出 `JNI_OnLoad`；明确链接 Android 的 `libdl.so / liblog.so / libc.so`，避免依赖系统库偶然全局可见。包名、精确引擎 Build-ID、原探针 helper 和 pump 指令指纹均有检查。它仅遍历公开活动对象并读取己方两个技能控制器，不调用游戏技能函数、不提交动作。

日志 tag 为 `FirstLightHero`，格式 `firstlight-hero-research/1`，包含己方源 UID、场次、tick、控制器槽及 `raw_cooldown / raw_max_charges / raw_charges / raw_flags / cost_stat`。字段名明确为 raw，未声明时间单位或模型可用性。`activate_ability` 恒为 false。`collect_hero_trace.py` 会把这些行另存为 `hero-native.jsonl`。

构建入口：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\Build-HeroProbe.ps1
# 用自己的签名材料；密码仅通过文件交给 apksigner，不写入配置或命令行
.\.venv\Scripts\python.exe .\tools\prepare_hero_research.py `
  --out .\build\hero-probe\nulls-little-prince-research.apk `
  --keystore <自己的密钥文件> --ks-key-alias <别名> --ks-pass-file <密码文件>
```

编译优先使用 `config.build.ndk` 下的 Android ARM64/API31 clang；本机没有保留 NDK，研究构建使用 `config.build.zig` 指定的 Zig 0.13.0，以及 `config.build.arm64_link_libraries` 指定的本机 ARM64 系统链接输入。这些输入与工具全部留在 `build/`，不迁移，不新增运行时 Python 依赖。JDK 17 与 build-tools 37 路径仍仅配置在 `config.json`。本次下载来源为 [Adoptium](https://adoptium.net/temurin/releases/?version=17) 和 [Google SDK 仓库](https://dl.google.com/android/repository/repository2-1.xml)，下载校验与链接输入来源记录留在本机 `build/hero-research/`。

打包器校验正式 JNI-fixed APK 和原探针的固定哈希，拒绝重复包装；只改变探针入口、增加原探针备份库、替换签名。签名前后逐条核对原文件内容，包括 DEX、manifest 和资源；签名证书必须与正式包一致，否则不输出产物。另做 16 KB 原生库与普通 ZIP 对齐检查。正式 `game/` APK 不覆盖，研究 APK 与报告均在 `build/hero-probe/`，不默认随迁移导出。

已生成的第一版研究 APK SHA-256：`e46dcbfd6844f651e0418b5339055a48f69b7469ae2a99142c7ce0b82bfb2ed1`；原有 11,716 个条目内容保持不变。此为构建校验结论，尚不代表设备加载、控制器语义或技能执行已经验证。

用户手动运行项目根目录 `Install-HeroResearch.cmd` 可向配置指定设备覆盖安装。脚本校验研究报告/哈希，只执行 `adb install -r`，不卸载、不清数据、不启动游戏。若研究版不能正常启动，由用户运行原有 `tools/Install-Game.ps1` 覆盖回正式 JNI-fixed 包，签名保持一致；不得因研究失败自动卸载应用。

对本包 APK 中精确引擎做静态反汇编，得到以下研究线索；**这些函数没有被本次程序调用，读取偏移尚未经动态生命周期对照，不能据此直接开启能力**：

| 线索 | 固定 ARM64 引擎定位 |
| --- | --- |
| 类型 189 的带来源构造函数 | `0xe57d94`；参数表现为 command、context、source entity |
| 类型 189 的执行函数 | `0xe57df4`；检查来源实体、归属、技能控制器及费用 |
| 来源/技能可用检查 | `0x109b73c`，随后进入 `0x10a47c0` |
| 己方玩家的两个控制器候选 | player `+0x3a0 / +0x3a8` |
| 控制器候选字段 | `+0x78` 冷却、`+0x80` 次数、`+0x90` 角色数据；语义及单位待实测 |
| 卡牌关联的技能静态数据 | character data `+0x710`；技能费用候选 `+0xb4` |

后续必须先只读采集“部署前 → 技能可用 → 施放/护卫出现 → 耗尽 → 死亡 → 再部署/新局”，核对真实冷却、次数、技能阶段与归属。未知值不补零，不能只按“施放过一次”预测次数或技能状态。

然后开发可维护的原生技能请求/ACK 通道：绑定场次、座位、源 UID、技能与控制器；执行前再次检查真实状态及费用；明确支持身份并在预检中协商。技能的确认来自技能运行状态变化，不能套用普通出牌的“手牌槽轮转”确认。失效、超时、拒绝与终局仍需要暂停/清队列保护。

对已有 APK 的任何改造均需保留 JNI 修复、先产出独立可验证文件、检查签名兼容，再安排用户手动对局验收。不能自动卸载、清数据或更换账号。没有验证新执行通道前，不改变正式 APK 和 profile。

## 再次手动采集

由用户打开游戏、停在大厅并关闭其他 AI。运行以下命令，出现“只读英雄采集已准备就绪”后，再由用户手动开训练营、出牌和施放技能：

```powershell
.\.venv\Scripts\python.exe -X utf8 .\tools\collect_hero_trace.py --seconds 600
```

采集器仅连接配置设备，使用现有只读读取器，保存己方及公开帧、严格筛选的 RoyaleBot 指令提交日志；不发送出牌、技能或 UI 操作。日志目录下写入 `stop.request` 可停止，也可在控制台 Ctrl+C；默认到时自动停止。不清空设备 logcat。

回退本轮模型适配时，恢复 `app/firstlight_bridge.py` 的改前版本，移除新增的 `app/hero_abilities.py`、采集工具及对应测试/文档后重新生成迁移清单。当前正式二进制和配置未更换，因此无需重装游戏。
