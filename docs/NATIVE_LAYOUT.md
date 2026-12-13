# 读取器定位备忘

只适用于本包固定的 **Null’s Royale 16.635.1 ARM64 引擎**。新设备仍须检查 ABI、root、映射路径和真实运行；新版本不能照搬偏移。C 源码是当前读取实现的准确依据，本页用于快速定位。

- 引擎 SHA-256：`0b580222e5a3502cf153bb5e6297ec32d2b154b605b777c74873dd75722e4eaa`
- Build-ID：`179ac4bd38c205bc5041d372a79f1c2f929b1c30`
- 源码：[tower_reader.c](../reader/tower_reader.c)、[fast_state.inc](../reader/fast_state.inc)
- 已验证读取器：Android API31 / x86_64；它读取的是转译进程中的 ARM64 游戏对象，指针按 64 位处理。

## 对局、身份与完整状态

| 入口/字段 | 当前定位 |
| --- | --- |
| libg 基址 | 目标 `/proc/PID/maps` 中 offset=0 且匹配 `/lib/arm64/libg.so` 的映射 |
| 场景入口 | `libg + 0x1b7d210` 单例 → `+0x28` 控制器；控制器 `+0x30 == 9` |
| 对局 manager/state/tick | 控制器 `+0x90` → manager；manager `+0xa8` → state，`+0x60` → tick |
| 当前对象集合 | state `+0xe0` → 中间对象 `+0x10` → 管理器；向量 `+0x08`、长度 `+0x14` |
| 己方身份 | `own_elixir` 用 state 中本地身份和两侧身份匹配；不按固定 owner=0 猜测 |
| 己方玩家/牌组 | state `+0xe0 + owner*8`、`+0x88 + owner*8` |
| 己方圣水 | player `+0x2f8`，两次读一致；范围 0..100000，10000 原始单位为 1 费 |
| 手牌/轮转 | player 的 `+0x210/+0x21c`、`+0x220/+0x22c`；这些值是牌组索引，不是卡牌 ID |
| 公开角色/建筑 | `fast_snapshot` 按 LogicData 类型 34/35 遍历；读取实际 UID、owner、角色数据、位置和 HP |
| 公开投射物及区域 | LogicData 类型 10/22，字段在 `public_objects`；定位见 [clashmaster_public.inc](../reader/clashmaster_public.inc) |
| 部署倒计时与相邻 tick 位移 | LogicCharacter `+0x15c` 为剩余部署毫秒；位移由同一对象的相邻 tick 坐标求差，见 [public_motion.inc](../reader/public_motion.inc) |

`attest` 同时检查 Build-ID 及关键 ARM 指令指纹；`battle` / `fast_snapshot` 读取前后检查 tick、场次、对象集合及双份完整状态一致。不要把这些检查替换成“只要有指针就读”。

## 特殊塔运行对象

| 内容 | 当前定位 |
| --- | --- |
| 塔的动作组件 | 塔 `+0x28`；组件的运行对象向量/容量/长度为 `+0x50/+0x58/+0x5c` |
| 运行对象归属 | 对象的 stat `+0x18`、source `+0x20`；检查 vtable、source 是否仍在本局且 owner 合法 |
| 飞刀 init/tick | `libg + 0x010a1270 / 0x010a129c` |
| 飞刀运行值 | `+0x60` 数量，`+0x64` 装填累积；stat `+0xec/+0xf0/+0xf4` 为容量/时长/增量 |
| 厨师 init/tick | `libg + 0x010a5378 / 0x010a53ac` |
| 厨师运行值 | `+0x68/+0x6c/+0x74/+0x78` 为开场等待、烹饪累积、投掷等待、目标指针 |
| 厨师阈值/开场时长 | stat `+0xec` 经对应 accessor 语义乘以 20 得到烹饪阈值；stat `+0x184` 为开场等待总时长 |

已观测：飞刀数量 0..8 与 0..900 ms 装填；厨师 7000 ms 开场等待、460000 阈值、发饼扣除与 250/200/150/100/50 ms 投掷倒计时。负值如厨师 `-1/-50` 有特定阶段含义，不能统一 clamp 为 0；Python 适配中也区分不可用、无目标和死亡目标。

厨师目标仅在仍属于当前对象集合、归属正确且当前模型帧中可见时发布。倒塔后不再要求已移除的运行对象；新局丢弃历史。不要重新采用全堆扫描替代当前的活动对象链。

## 移植到新版本或新 ABI

先只读验证精确二进制、字段语义和变化，再加入独立 profile、指纹与测试。单纯调整 `abi`、Build-ID 或哈希会绕过保护，不能证明布局正确。进程内读取器还涉及线程安全、对象销毁与加载流程；它不会自动消除版本相关偏移。
