# AideLink 工具脚本

## 测试

`scripts/test.ps1` 当前分层：

- **fast**：
  - pytest 执行 `tests/server/` 和 `tests/` 根目录的 `test_*.py`，覆盖 unittest 与 pytest 风格用例。
  - Node 可用时逐文件执行 `tools/aidelink-ide-extension/tests/*.test.js`；缺失 Node 时明确显示 `[SKIP]`。
  - Node 可用时执行 `tests/mobile_*.test.js`，覆盖手机端草稿、请求状态及离线缓存边界。
- **standard**：fast + `server/` Python 语法检查 + Web 与扩展 JavaScript 语法检查 + Android JVM 测试
- **full**：standard + Android `assembleDebug`

```powershell
.\scripts\test.ps1 -Tier fast
.\scripts\test.ps1 -Tier standard
.\scripts\test.ps1 -Tier full
```

运行 `fast` / `standard` 需要先安装开发依赖（`pytest` + 服务运行时依赖）：

```powershell
python -m pip install -r requirements-dev.txt   # 仓库根，包含 -r server/requirements.txt + pytest
```

Python 测试期间会关闭全局第三方 pytest 插件自动加载，结束后恢复原环境设置，避免本机额外插件干扰。任一步骤失败即停止，缺失 Node 的检查会明确标记跳过；当前回归结果见 [`PROGRESS.md`](../PROGRESS.md) §4 和 [`TECH_DEBT.md`](../TECH_DEBT.md) 末尾。

手机 PWA 的浏览器验收可单独运行 `node tests/mobile_pwa.e2e.cjs`，需要可用的 Playwright 与 Chromium。非默认位置的 Playwright 可通过 `AIDELINK_PLAYWRIGHT_MODULE` 环境变量指定。该验收自动启动临时 loopback 服务，聊天、草稿和派发请求均由 mock 接口接收，不触碰真实任务。

App 对齐的三批验收分别运行 `node tests/mobile_parity.e2e.cjs`、`node tests/mobile_composer.e2e.cjs`、`node tests/mobile_tools.e2e.cjs`，覆盖任务闭环、输入与离线随记、IDE 操作与截图裁剪；它们也只连接隔离 mock 服务，不操作真实 IDE。裁剪保存的显示器身份校验由 `tests/server/test_mobile_tools_crop_guard.py` 覆盖。

第四批运行 `node tests/mobile_final_parity.e2e.cjs`，覆盖批量任务部分失败 / 未确认停止、项目 / 目标隔离、屏幕控制确认与无 IDE 入口、OpenCode 会话与空会话创建。上游认证 / 跨项目过滤 / 原始错误脱敏由 `tests/server/test_mobile_opencode_sessions.py` 通过 mock 请求验证，验收不会创建真实会话或操作显示器。

第五批运行 `node tests/mobile_offline.e2e.cjs`，覆盖自定义快捷回复、本机显示设置、手动截图、离线重载与手动同步、丢失回执重试、原项目归属和本机存储失败。`tests/server/test_mobile_offline_import.py` 使用临时任务存储覆盖并发去重、项目校验和读写失败，禁止用生产桥接服务演示创建任务。

## 提交前检查

提交前运行此脚本，展示工作区改动、检查冲突标记与语法，并调用分层测试入口。

### Windows (PowerShell)
```powershell
.\scripts\pre-commit-check.ps1
```

### Linux/macOS (Bash)
```bash
bash scripts/pre-commit-check.sh
```

## 快捷安装

将 APK 安装到手机的快捷脚本。

### Windows (PowerShell)
```powershell
.\i.ps1                                  # 默认设备（ADB 默认端口）
.\i.ps1 "<device_ip>:<adb_port>"         # 将占位符替换为目标设备地址
```

### Windows (CMD)
```cmd
i                                       # 默认设备（ADB 默认端口）
i "<device_ip>:<adb_port>"               # 将占位符替换为目标设备地址
```

## Git 工作流

详细的 Git 工作流说明请参阅 [docs/git-workflow.md](../docs/git-workflow.md)。
