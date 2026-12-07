# AideLink Windows 安装包构建说明

本文说明如何在本机构建 Windows 安装包、产物落在哪里、清单里记录了什么，
以及 CI 里两条流水线分别做什么。

## 1. 入口

| 用途 | 脚本 |
| --- | --- |
| 一键构建（准备运行时 → staging → 校验 → 编译 → 清单） | `installer/build-release.ps1` |
| 单独准备内置 Python 运行时 | `installer/prepare-embedded-runtime.ps1` |
| 单独生成 staging 目录 | `installer/build-staging.ps1` |
| 单独校验 staging | `installer/validate-staging.ps1` |
| 签名（发布前） | `installer/sign-release.ps1` |
| 安装后自检 | `installer/verify-install.ps1` |

`build-release.ps1` 会按顺序调用上面三个准备脚本（`prepare-embedded-runtime`、
`build-staging`、`validate-staging`），最后用 Inno Setup 编译安装包并写出清单。
日常只需要调用 `build-release.ps1`。

## 2. 前置条件

构建机需要：

- Windows 10/11 x64（安装包只支持 64 位 Windows 10 及以上）。
- Git：版本号来源与干净工作区检查依赖 Git。
- **完整版** CPython **3.12.10 x64，且带 Tcl/Tk**。浮窗运行时要从这套完整
  Python 里收割 `Lib\tkinter`、`tcl` 目录和 `_tkinter.pyd` 等原生 DLL；
  embeddable 包里没有 Tk。多套 Python 时用 `-PythonSource <解释器路径>` 指定。
- Inno Setup 6（`ISCC.exe`）。脚本会自动在
  `%LOCALAPPDATA%\Programs\Inno Setup 6`、`%ProgramFiles(x86)%\Inno Setup 6`、
  `%ProgramFiles%\Inno Setup 6` 和 `PATH` 里查找，找不到时可用
  `-CompilerPath` 指定。
- 外网：运行时准备阶段要下载 python.org 的 embeddable 包和 pip 依赖。

## 3. 构建

```powershell
# 在仓库根目录执行（先切到你的仓库路径）
Set-Location <仓库根目录>
.\installer\build-release.ps1
```

常用参数：

| 参数 | 说明 |
| --- | --- |
| `-OutputDir <dir>` | 输出目录，必须是 `installer\output` 的子目录；默认 `installer\output\release\<UTC 时间戳>`。 |
| `-Version <x.y.z>` | 覆盖版本号。默认取 Git 跟踪的 `server\version.json`，覆盖时会在清单里记成 `version_source = cli-override`。 |
| `-CompilerPath <ISCC.exe>` | 手动指定 Inno Setup 编译器。 |
| `-RuntimeDir <dir>` | 内置运行时目录，默认 `installer\runtime-build`。 |
| `-SkipRuntimePreparation` | 复用已有的 `installer\runtime-build`，跳过下载与依赖安装。 |
| `-AllowDirty` | **仅本地测试**：允许在工作区有未提交改动时构建。 |

### 干净工作区是默认要求

`server/version.json` 是唯一的版本来源，而且必须被 Git 跟踪，否则脚本直接失败。
构建前脚本会检查 `git status --porcelain`：

- 工作区干净：正常构建。
- 工作区有改动（已跟踪文件的修改或未跟踪文件）：**默认拒绝构建**，
  提示先提交，或显式加 `-AllowDirty`。
- `-AllowDirty` 只能在本地调试用。清单里会记 `dirty = true`、
  `dirty_override_allowed = true`，并写明「本包仅供本地测试，不可发布」。

版本号必须是严格的 `x.y.z` 数字格式，`server\version.json` 里的值和命令行覆盖值
都会校验：`1.0`、`1.0.16-beta`、`v1.0.16`、`1.0.16 `（尾随空格）都会被拒绝。
命令行覆盖值与 `server\version.json` 不一致时会打警告，并以命令行值为准，
同时在清单里留下 `version_source = cli-override`；没有覆盖时
`version_source` 保持 `server/version.json`。

### 输出目录

- 所有产物只能写在 `installer\output` 的**子目录**里，写到别处会被拒绝。
- 目标目录已存在且**非空**时直接拒绝覆盖，不会静默往里写。
- `installer\output`、`installer\staging`、`installer\runtime-build` 都在
  `.gitignore` 里，不入库。

### 产物

```text
installer/output/release/<时间戳>/
├─ AideLink-Setup.exe            安装包
├─ AideLink-Setup.exe.sha256     安装包 SHA256（ASCII 文本）
├─ build-manifest.json           构建清单
└─ compile.log                   Inno Setup 编译日志（已去掉构建机绝对路径）
```

## 4. 构建清单 build-manifest.json

清单随安装包一起发布，用来追溯「这个包是用什么源码、什么工具、什么依赖打出来的」。

| 字段 | 含义 |
| --- | --- |
| `version` / `version_source` / `version_file_value` | 最终版本号、来源（`server/version.json` 或 `cli-override`）、以及 `server/version.json` 里的原值。 |
| `commit` | 构建时的 Git commit。 |
| `dirty` / `dirty_override_allowed` / `dirty_note` | 是否脏工作区、是否显式放行、以及「不可发布」的说明。 |
| `built_at_utc` | 构建时间（UTC）。 |
| `output_dir` | 相对仓库根的输出目录，例如 `installer/output/release/20261025-120000`。 |
| `toolchain` | Inno Setup 版本、内置 Python 版本与位数、是否本次重新准备了运行时、构建机 Python 版本、Git 版本。**不记录任何绝对路径。** |
| `dependencies` | `server/requirements.lock` 里锁定的依赖及版本。 |
| `inputs` | `server/version.json`、`server/requirements.lock`、`installer/AideLink.iss` 的 SHA256。 |
| `artifacts` | 安装包文件名、相对路径、SHA256、字节数。 |

脚本在写出清单前会做一次绝对路径扫描（盘符路径、`file://`、UNC 路径、
`/Users/`、`/home/`），命中就拒绝写出。

## 5. FRP（高级隧道）是可选功能

- FRP 隧道是**进阶功能**，不配置不影响基础离线使用（面板、手机网页版、
  任务派发、托盘浮窗等都不依赖它）。
- 仓库里的 `server/frpc.exe` 属于构建产物性质的二进制，被 `.gitignore` 的
  `*.exe` 规则忽略。**新克隆的仓库里没有这个文件**，所以默认构建出来的安装包
  也不包含它。
- 需要随包分发 FRP 时，由构建者**自行提供已校验的 `frpc.exe`**（放到 staging
  对应目录后编译），脚本不会自动去下载。本轮不实现构建期下载。
- 没有内置 `frpc.exe` 时，服务端在用户首次启用 FRP 时会走运行期下载逻辑，
  这一步需要外网；下载失败时 FRP 不可用，其他功能不受影响。
- Cloudflare Tunnel 一律不内置，需要用户自己安装。

更完整的离线/在线能力边界见 `docs/release/OFFLINE_COMPONENTS.md`。

## 6. CI 流水线

### `.github/workflows/ci.yml`（每次 push / PR）

Windows runner，Python 3.12.10，Node 22。三个 job：

1. `targeted-tests`：核心定向测试，**必测清单缺文件直接失败**，不会静默跳过。
   包含安装生命周期、上传策略与私有上传目录、浮窗 IPC、配对鉴权、公开发布资源、
   公开安全守卫、JSON/状态结构、配置路径、进程清理、Windows 权限、手机离线导入、
   安装数据路径与数据目录迁移等；并按主题（`lifecycle`/`upload`/`ipc`/`offline`/
   `security`/`data`/`distribution`/`policy`/`portability`）自动追加新文件。
   必测清单里的文件必须已经提交进仓库：CI 跑的是 checkout 出来的内容，
   本地新建但没提交的测试文件在 CI 里不存在，会让这个 job 明确失败并列出
   缺哪个文件，而不是悄悄少跑一个。
2. `node-tests`：手机网页版 `tests/mobile_*.test.js`（`node --test`）、
   IDE 扩展 `tools/aidelink-ide-extension/tests/*.test.js`，以及对
   `server/static/js`、`server/static/mobile` 下所有 JS 做 `node --check`。
3. `full-regression`：**发布前的强制闸门**。跑完整 `tests/server` 套件，
   有失败就失败，不用 `continue-on-error` 把它标绿。失败清单会写进 job summary
   并上传完整日志。

测试隔离：所有 Python job 都设置 `AIDELINK_TESTING=1`（导入时不再拉起 adb、
不启动 IDE 扫描）、`PYTHONPATH=server`（显式声明服务端导入根），并把
`AIDELINK_DATA_DIR` 指向 runner 临时目录，测试不会写进源码目录的
`config.json` / `state/`。

> 当前 `full-regression` 是**红的**。在 HEAD（`194a6ac`）干净副本上复跑确认的
> 既有失败共 11 个，集中在：
> `tests/server/test_media_watcher_web_dispatch.py`（8 个）、
> `tests/server/test_video_workflow_plugin.py`（2 个）、
> `tests/server/test_web_injection_harvest_import.py`（1 个）。
> 完整套件其余部分未逐项复跑，遇到新失败要一并登记。修好之前不要发布，
> 对应 `docs/release/PUBLIC_RELEASE_WORKLIST.md` 里未完成的那一项。

### `.github/workflows/build-windows.yml`（手动触发）

- 触发方式：GitHub Actions 页面上的 **Run workflow**（`workflow_dispatch`），
  可选填一个版本号覆盖 `server/version.json`。
- 步骤：校验构建机 Python 3.12.10 x64 且带 Tcl/Tk、确认 Inno Setup 6、
  跑一遍定向测试和 JS 语法检查（构建前置条件），然后调用
  `installer/build-release.ps1` 构建安装包。
- 产物：**只上传 Actions artifact**（`AideLink-Setup-<run number>`），
  **不创建 GitHub Release**，不推送任何 Release 资产。
- checkout 是干净的，所以构建脚本不需要 `-AllowDirty`；测试日志写在
  runner 临时目录，不污染工作区。

## 7. 签名与安装验证

发布前给 `AideLink-Setup.exe` 加受信任的代码签名：

```powershell
.\installer\sign-release.ps1 -InstallerPath .\installer\output\AideLink-Setup.exe -CertificateThumbprint <证书指纹>
```

证书文件和密码不入库；PFX 密码只通过当前会话的 `AIDELINK_SIGNING_PFX_PASSWORD`
传入。安装到测试机后用 `installer/verify-install.ps1` 自检。

## 8. 常见问题

| 现象 | 原因与处理 |
| --- | --- |
| `工作区存在未提交改动，发布构建默认拒绝` | 先提交；或本地调试加 `-AllowDirty`（清单会标记不可发布）。 |
| `输出目录已存在且非空，拒绝覆盖` | 换一个 `-OutputDir`，或手动清理旧目录。 |
| `未找到 Inno Setup 编译器 (ISCC.exe)` | 安装 Inno Setup 6，或用 `-CompilerPath` 指定 `ISCC.exe`。 |
| `完整 Python 缺少 Tcl/Tk 组件` | 构建机 Python 不是带 Tk 的完整版，换一个或用 `-PythonSource` 指定。 |
| `Embedded Runtime 缺少 python.exe` | `-SkipRuntimePreparation` 时，`installer\runtime-build` 必须是已准备好的运行时。 |
| `清单包含绝对路径，拒绝写出` | 依赖锁定文件或 `.iss` 里混进了本机路径，先修掉再构建。 |

## 9. 本流程不做的事

- 不发布 GitHub Release，不上传公网下载页。
- 不在 CI 里安装到真实机器，不做真实分发。
- 不自动下载 FRP 客户端（需要随包分发时由构建者提供已校验的组件）。
- 不修改运行时准备逻辑与安装脚本本身。
