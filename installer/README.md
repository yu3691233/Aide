# Windows 安装包

`AideLink.iss` 是正式 Windows 安装包的入口，使用 Inno Setup 构建。

发布流水线需要先生成以下 staging 目录：

```text
installer/staging/AideLink/
├─ server/       AideLink 服务端代码和资源
├─ runtime/      内置 Python 运行时或已验证的虚拟环境
└─ start_services.vbs
```

当前仓库仍保留根目录 `install.ps1`，用于开发机和故障排查。安装包不应依赖用户预装 Python、Git 或仓库目录。

生成 staging：

```powershell
.\installer\build-staging.ps1 -Clean
.\installer\validate-staging.ps1
```

安装到测试电脑并启动后，可运行：

```powershell
.\installer\verify-install.ps1
```

它会检查安装文件、`/ping` 健康状态和托盘唯一性。

正式发布使用 Python Embeddable Runtime：

构建机需安装相同版本（默认 3.12.10）的 x64 完整 Python，并包含 Tcl/Tk。
准备脚本会将浮窗所需的 Tkinter、Tcl/Tk 和原生 DLL 一起打入运行时；安装用户不需要安装 Python。
如构建机有多个 Python，可向 `prepare-embedded-runtime.ps1` 传入 `-PythonSource <解释器路径>`。

```powershell
.\installer\prepare-embedded-runtime.ps1
.\installer\build-staging.ps1 -Clean -RuntimeSource .\installer\runtime-build
.\installer\validate-staging.ps1
```

这样安装包不依赖构建机的 `pyvenv.cfg` 或系统 Python 路径。

安装完成后不会自动启动 AideLink。用户可从开始菜单或桌面快捷方式手动启动；如需每次登录后自动运行，再从托盘菜单开启“开机启动 AideLink”。

## 发布签名

正式发布前应为生成的 `AideLink-Setup.exe` 添加受信任的代码签名，避免 Windows 和安全软件将新发布的安装包判为低信誉。不要使用自签名证书作为发布签名。

建议将购买的 OV/EV 代码签名证书安装到发布机的 Windows 证书存储或硬件令牌中，再执行：

```powershell
.\installer\sign-release.ps1 -InstallerPath .\installer\output\AideLink-Setup.exe -CertificateThumbprint <证书指纹>
```

若证书仅以 PFX 提供，密码只在当前 PowerShell 会话通过 `AIDELINK_SIGNING_PFX_PASSWORD` 传入；证书文件和密码都不得提交到仓库。脚本会使用 RFC 3161 时间戳并在签名后立即校验。

构建前必须在干净 Windows 环境验证：双击安装、启动托盘、健康检查、升级、卸载，以及卸载时保留用户数据。

## 本机安装验证（2026-10-11）

已从当前工作区生成 `1.0.16` 安装包，约 68.1 MiB，位于
`installer/output/AideLink-Setup.exe`，旁边提供对应 SHA256 校验文件。
当前未签名，尚未发布到 GitHub Release。

本机使用独立 AppId、安装目录和快捷方式的测试安装包，验证安装、默认端口启动、
托盘/守护进程归属、重复启动、电脑与手机页面、内置 Tcl/Tk、覆盖升级和卸载。
启动测试移除了 PATH 中的系统 Python，并清除了 Python/AideLink 配置环境变量。
覆盖升级保留了测试配置和聊天记录；测试后恢复源码服务，并确认源码与旧目录的配置未变。
详细执行结果在 `installer/output/local-install-test-result.json`，这些运行产物不入库。

另一台电脑可复制 `AideLink-Setup.exe` 和 `.sha256` 文件，双击安装，然后从快捷方式启动，
检查托盘、浮窗、管理面板及手机连接。仍需实测安装向导的手动操作、新电脑依赖和防火墙行为。
安装包无需预装 Python 或 Git；是否在新电脑完全独立运行，以该次测试为准。

上述记录针对当时的 1.0.16 包，本轮更改后必须重新构建并验收，不能沿用该结果。

## 本轮发布准备（2026-10-25）

- 安装器仅接受 Windows 10 及以上 x64，不承诺 ARM64 支持。
- 安装版数据位于 `%LOCALAPPDATA%/AideLinkData/<安装标识>`；源码运行保持原存储位置。升级首次启动只复制旧数据中的缺失项，不覆盖新数据。
- 卸载默认保留数据。明确选择清除时，删除本安装的配置、配对、记录、附件及任务工作副本，也清理可再次迁移的旧数据副本；外部项目文件夹不删除。静默卸载只有显式 `/PURGEUSERDATA=1` 才清除数据。
- 停止进程和清理登录启动项均检查所属安装目录。浮窗互斥锁和控制信号也按安装区分；多个实例仍需配置不同的桥接服务端口。
- 安装用户无需联网下载 Python 依赖；二维码库随包提供。ADB、FRP 与模型服务另见 [组件边界](../docs/release/OFFLINE_COMPONENTS.md)。
- 完整构建命令、清单和校验和见 [构建文档](../docs/release/BUILDING.md)。发布默认拒绝有未提交改动的工作区；`-AllowDirty` 只用于本地验证。

用户首次启动后打开本机管理页面，点击“首次使用”，添加项目并检查 IDE，手动验证首条任务。默认仅监听本机；手机连接需在设置中启用局域网访问并重启，再由电脑批准配对。防火墙规则、真实手机与干净 Windows 10 需要实测。
