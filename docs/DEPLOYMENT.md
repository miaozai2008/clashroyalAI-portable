# 异地部署

本包用于 Windows x64、Python 3.12 x64、MuMu Android 12 x86_64（ARM 转译）及固定 Null’s Royale 16.635.1。模拟器实例需要 root 和 ADB，并采用已验证的无 Play 商店环境。

1. 在目标电脑完整解压 ZIP，安装本机的 Python 3.12 x64 和 MuMu。手动创建并打开目标 Android 12 实例。
2. 双击 `Setup.cmd` 创建虚拟环境并安装依赖。没有 `py` 启动器时，可在 PowerShell 中运行 `powershell -ExecutionPolicy Bypass -File .\tools\Setup.ps1 -Python C:/Python312/python.exe`。离线安装可在同平台和 Python 版本的联网电脑上用 `python -m pip download -r requirements.txt -c constraints.txt -d wheels` 准备依赖，再以 `-Wheelhouse` 指向目标机上的该目录。
3. 修改 Setup 新建的 `config.json`，把 `device.serial` 改为目标实例显示的 ADB 地址。包内模板的回环地址只是示例。
4. 在项目根目录运行 `powershell -ExecutionPolicy Bypass -File .\tools\Install-Game.ps1`。脚本检查 APK 哈希并向配置指定实例覆盖安装。遇到签名不符时由用户处理原安装。
5. 手动打开游戏、在新实例登录自己的账号并停在大厅。运行 `Check-Device.cmd` 检查连接、引擎和游戏端能力。
6. 双击 `Start-Online-AI.cmd`。看到就绪提示后手动进入训练营。结算后可以继续手动开局。观战和回放时自动暂停，首次看到对局已到第 90 刻则等待下一局。切换到其他对战模式前请停止 AI。用 `Stop-Online-AI.cmd` 或 Ctrl+C 停止。若只需要读取和记录决策，使用 `Observe-Online-AI.cmd`。

安装好依赖后，可在不连接模拟器的情况下核对归档完整性和模型。

```powershell
.\.venv\Scripts\python.exe -I -B -X utf8 .\run.py --verify-bundle --check
```

部署包提供独立版 APK（`game/training.apk`）、固定模型、运行程序和配置模板。游戏登录在目标实例完成。启动器只连接 `config.json` 指定的设备；打开模拟器、进入大厅、换牌组和开局由用户手动操作。


本机部署包使用单 DEX 独立版。已安装对应无修复测试包时可跳过安装。原创代码按 Apache-2.0 发布，详见随包 LICENSE 和 NOTICE。此部署包包含游戏、权重及工具，仅用于个人迁移。
