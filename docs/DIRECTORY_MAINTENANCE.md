# 目录维护

## 正式安装和本机回退

正式版由 `game/training.apk`、`game/training.json`、`profiles/`、`bin/readers/x86_64/` 和对应程序组成。已使用同一哈希的用户无需重装。新环境请按[部署指南](DEPLOYMENT.md)操作。设备检查失败应核对配置、游戏版本和签名。不要卸载、清数据或修改哈希绕过校验。

后续升级前请保留完整、已验收的独立版。回退时恢复同一版本的整套文件，先离线检查，再由用户按需安装兼容签名的 APK。没有自动降级或旧通道回退入口。

正式版已切换为单 DEX 版本。旧修复包及临时测试入口已退役。曾安装无修复实验版的用户直接使用根目录启动脚本即可。

## 本机资料与导出

| 路径 | 用途 | 导出 |
| --- | --- | --- |
| `app/`、`native_channel/`、`reader/` | 推理、执行和采集源码 | 开发版完整保留，部署版仅取运行时 |
| `build/hero-research/` | 保留 NDK、JDK、Android 构建工具及研究材料 | 否 |
| `build/localplay/` | 原生库和候选 APK 的构建输出 | 否 |
| `build/validation-history/` | 之前的读取器、实验构建和历史验证，路径可能已变更 | 否 |
| `runs/` | 本机对局及诊断日志 | 否 |
| `private/` | 签名、原始 APK、账号恢复材料和退役文件，仅由本人保管 | 否 |
| `config.json`、`.venv/` | 机器配置和本机 Python 环境 | 否 |

2026-12-13 起，正式部署、执行、检查及重建均使用独立版。旧客户端源码、专用脚本、测试及构建记录归入 `private/retired-channel-20261213/`，不再参与测试、加载或分发。两份退役 APK 和四份测试 APK 已清理，历史记录中的路径和摘要仅供追溯。不要从归档运行安装器或启动器。

## 控制本机占用

- 日常开发运行 `native_channel/build.py` 只编译原生库。需要安装验收时才指定 `--sign-local`，每份签名 APK 约 803 MiB。验收后保留构建记录、源码和已验证的正式包，避免在历史目录重复保存整包。
- 本机对既有的大型对局日志、工具链文件及部分 PyTorch 静态库使用 NTFS 透明压缩。文件路径和读取方式不变。资源管理器的“大小”显示逻辑长度，“占用空间”反映压缩效果。复制到其他文件系统时请按未压缩大小预留空间。
- 清理缓存时只处理可重建的 Python 字节码和 pytest 缓存。`runs/` 中的原始帧用于回归和动作确认，`private/` 中的原版游戏、签名和账号恢复资料应单独保管。

本机 Python 3.12 仍由 `%LOCALAPPDATA%/Programs/FirstLight-Python312` 提供。不要随旧工程一起清除。新电脑重新安装依赖。导出步骤见[开发指南](DEVELOPMENT.md#交付检查与导出)。

旧技术分析保存在 [通道调研](history/CHANNEL_RESEARCH.md)、[英雄适配](history/HERO_ADAPTATION.md)、[通用化](history/HERO_GENERALIZATION.md)和[矿工验证](history/MIGHTY_MINER.md)。原始验证摘要见[历史记录](history/validation-before-localplay.json)。
