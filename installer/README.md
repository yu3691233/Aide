# Windows 安装包原型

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
