# AideLink 技术债清单

> 本文件只维护仍需跟进的技术债。项目状态看 `PROGRESS.md`，AI 规则看 `AGENTS.md`。
>
> 状态：❌ 未完成 / ⚠️ 待核查 / ✅ 已完成
>
> 更新时间：2026-08-04（在 2026-07-24 核查基础上，新增浏览器扩展 P2-010 / P2-011 两项）

---

## P0 — 安全与稳定性

| ID | 状态 | 技术债 | 位置 | 建议动作 |
|---|---|---|---|---|
| P0-001 | ✅ | MiniMax API Key 仍使用环境变量读取，无明文残留 | `server/` | 已核查：`call_assistant.py` / `config.py` / `free_model_scheduler.py` / `routes/project_routes.py` 均通过 `os.environ.get("MINIMAX_API_KEY")` 读取；仓库内无 `api_key = "..."` 形式的硬编码 |
| P0-002 | ⚠️ | JSON 状态文件写入是否已全部走安全读写 | `server/`、`server/state/` | `json_utils` 已普及（>180 处调用，覆盖 safe_read_json / safe_write_json / atomic_write_json / append_to_json_list / read_json_or_default）。剩余直接 `json.dump/load` 多用于 HTTP 序列化或 `task_runtime.migrate_from_task_context` 等一次性迁移代码，不再写状态文件 |
| P0-003 | ✅ | `evolution_daemon.py` / `self_evolution.py` 当前可用性已确认 | `server/` | `python -m py_compile` 全部通过；`evolution_routes.py` 仍通过 `evolution_bp` 注册；`project_scanner.py` 也保留了两者的展示条目 |

---

## P1 — 产品化阻碍

| ID | 状态 | 技术债 | 位置 | 建议动作 |
|---|---|---|---|---|
| P1-001 | ⚠️ | 本机路径硬编码是否仍有残留 | 全仓库 | 仓库内文件已不再包含旧私有路径或过时 AI 规则模板；仍需处理本地未跟踪的 `server/_fw_run.py` 运行产物 |
| P1-002 | ⚠️ | 上传接口鉴权与文件生命周期仍需补齐 | `server/` 上传相关路由 | 已完成扩展名白名单（`upload_policy.py`）、文件名 `secure_filename` 清理及请求前置限流（50 MB 上限）；继续补鉴权、所有权校验和过期清理 |
| P1-003 | ❌ | `/send` 等耗时链路可能仍同步阻塞 | Server 消息 / 任务链路 | 评估队列化、异步化或状态轮询；`/send/stream` 已提供流式响应但 `/send` 仍同步 |
| P1-004 | ✅ | `/evolution/submit` 当前定位已确认 | `server/routes/evolution_routes.py` | 正式功能：直接调用 `model_registry.call_model` 跑大模型对话，绕过 IDE 派发；不是实验也不是兼容入口 |
| P1-005 | ✅ | 多 IDE 规则文件是否仍重复 | `.github/`、`AGENTS.md`、`CLAUDE.md`、`server/.*rules` | 已统一以 `AGENTS.md` 为唯一项目级 AI 说明；其余入口仅保留短跳转，已删除固定 IDE 归属、强制 Git 操作、串行协作和强制委派规则 |
| P1-006 | ⚠️ | Windows 开启 UAC 时，远程控制管理员 IDE 仍需要用户在 PC 确认系统提权提示 | `server/windows_privilege.py`、Windows 安装器 | 后续评估安装阶段注册受限的高权限交互代理；禁止把任意命令执行暴露给安卓端 |

---

## P2 — 代码质量与维护成本

| ID | 状态 | 技术债 | 位置 | 建议动作 |
|---|---|---|---|---|
| P2-001 | ⚠️ | JSON 读取逻辑可能仍有重复 | `server/` | 与 P0-002 共用：剩余直接 `json.load/dump` 多为 HTTP 序列化、模型响应解析或一次性迁移代码，已不再写状态文件 |
| P2-002 | ⚠️ | `mascot.py` 与 `mascot_tray.py` 可能仍重复 | `server/` | 已抽共享基类 `mascot_core.MascotBase`，两者继承关系清晰；现仅剩不同入口（无托盘 vs 系统托盘），属设计差异而非重复代码 |
| P2-003 | ❌ | `call_co_workers.py` 串行调用多个 AI | `server/call_co_workers.py` | 增加超时、失败降级，必要时并发；当前仍是裸 `ask_assistant` 串行调用 |
| P2-004 | ⚠️ | 子进程调用退出码/错误处理需复查 | `server/` | 大部分 `subprocess.run/Popen` 已捕获 `stdout/stderr`，但 `bridge_watchdog.py`、`floating_window_app.py` 中部分 `Popen` 仍仅 `DEVNULL`，需结合现有 watchdog 与日志策略复查 |
| P2-005 | ⚠️ | `shell=True` 使用需复查 | `server/` | 仅 `server/routes/ide_routes.py` 的 OpenCode Web 启动 1 处使用 `shell=True`，命令拼接受 `project_dir` 影响；其余均已使用参数列表 |
| P2-006 | ✅ | watchdog / daemon 重启策略已具备退避与阈值 | `server/bridge_watchdog.py` | 退避 `delay=5 → max_delay=30`、内存阈值（warn 800 MB / kill 1600 MB）、日志 5 MB 滚动均已实现 |
| P2-007 | ⚠️ | Android 大文件仍需拆分 | `AideLink-app/` | `ChatScreen.kt` (63KB) / `ChatViewModel.kt` (119KB) / `UiLocatorService.kt` (87KB) / `HomeScreen.kt` (72KB) / `SessionListScreen.kt` (65KB) 仍偏大，优先拆 `ChatScreen/ChatViewModel` |
| P2-008 | ⚠️ | Web 控制台仍有既有初始化错误 | `dashboard.html`、`static/js/config.js` | `qrCodeInstance` 已抽到独立 `qr-modal.js`，无重复声明；`config.js` 的 `loadConfig` 仍直接对 `cfg-flask-host` 等 DOM 元素赋值，建议统一用 `safeAssign` 或加判空 |
| P2-009 | ✅ | 浮窗额度显示策略已约定 | `server/floating_window_app.py` | 命名空间已按 `ide_key` 隔离（`/api/codex/quota`），后端按 key 暴露、前端按选中 key 查询；后续新增第二 IDE 额度时按既定约定落地 |
| P2-010 | ⚠️ | 浏览器扩展依赖 ChatGPT 输入框选择器与页面 DOM | `tools/component-locator/locator-extension/content.js` | 任务完成回填依赖 `#prompt-textarea` / `.ProseMirror` 等选择器，ChatGPT 页面改版可能失效；控制台有「未找到 ChatGPT 输入框」调试日志可定位，需按新版 DOM 更新 `findComposer` |
| P2-011 | ⚠️ | 服务端缺少单条任务查询接口 | `server/routes/task_routes.py`、`tools/component-locator/locator-extension/background.js` | 扩展去重核实与完成回填均拉全量 `GET /api/tasks` 再按 task_id 匹配，任务量大时轮询成本高；建议增加 `GET /api/tasks/<task_id>` 单条接口 |

---

## P3 — 清理项

| ID | 状态 | 清理项 | 位置 | 建议动作 |
|---|---|---|---|---|
| P3-001 | ⚠️ | 备份脚本、一次性脚本、调试文件 | `server/`、根目录 | `server/_fw_run.py`、`server/_debug.py`、`server/_debug_truncated.py`（均为本地未跟踪）建议从工作区删除；`server/minimax_test.py` / `minimax_test_m3.py` 仍在 Git 跟踪，建议评估是否还需要保留 |
| P3-002 | ✅ | 测试图片、截图、日志、PID、APK、缓存 | 全仓库 | `.gitignore` 已覆盖 `*.log` / `*.pid` / `server/state/*.json` / `*.jpg` / `*.png` / `*.apk` / `build/` 等，新生成的运行产物不会入库 |
| P3-003 | ⚠️ | 运行状态 JSON 是否还在代码目录 | `server/` | 状态文件已统一在 `server/state/` 下；个别历史调试文件（`state/_fw_*.log`、`state/_debug_monitor.log`、`state/_tmp_devices.json`）为本地未跟踪残留，可在适当时机清理 |
| P3-004 | ✅ | 历史文档过时引用 | `docs/`、`server/*.md` | `server/EVOLUTION_GUIDE.md`、`server/COWORKER_OPTIMIZATION.md`、`server/DEVELOPMENT.md`、`server/FUSION_DESIGN.md`、`server/ANDROID_NATIVE_PLAN.md`、`server/rules_template.md` 已删除；`docs/architecture/*.md` 与 `docs/maintenance/` 头部需补过时提示后另行处理 |

---

## 已完成 / 已删除

| ID | 状态 | 事项 | 说明 |
|---|---|---|---|
| D-001 | ✅ | 旧 Android 归档目录已删除 | 不再作为技术债跟踪 |
| D-002 | ✅ | Happy 集成已删除 | 后续只按需参考有用功能，不恢复为当前依赖 |
| D-003 | ✅ | 根目录 `README.md` 已精简 | 入口文档已更新到当前状态 |
| D-004 | ✅ | `AGENTS.md` 已精简 | 只保留项目特有 AI 规则 |
| D-005 | ✅ | `PROGRESS.md` 已精简 | 当前状态与历史日志分离 |
| D-006 | ✅ | 上传请求前置限流 | 超限请求在 Flask 解析请求体时返回 JSON 413，落盘后仍保留精确文件大小复核 |
| D-007 | ✅ | 分层测试基线 | `scripts/test.ps1` 提供 fast / standard / full，Server 单测已扩至 410 项（Android 仍为 7 个 Kotlin 单元测试） |
| D-008 | ✅ | IDE 窗口绑定与自愈 | 用户绑定优先于内置标题规则，按进程、可执行文件、窗口类和标题评分匹配；Web 可保存、测试和重置 |
| D-009 | ✅ | 日志 bug 自动扫描误报收敛 | `task_routes_scanner.py`：阈值改为同签名累计 5 次、改增量扫描（记录字节偏移）、扩展假阳性名单（site-packages / _core / 警告级）、用级别头正则防 UserWarning 误中；`task_routes.py` 增加 `/api/admin/scan_bugs` 独立端点，去除 `/api/tasks` 隐式扫描；删除 `_legacy_scan_logs_for_errors_and_create_tasks` 死代码 |
| D-010 | ✅ | MiniMax API Key 全部走环境变量 | `call_assistant.py` / `config.py` / `free_model_scheduler.py` / `routes/project_routes.py` 均通过 `os.environ.get("MINIMAX_API_KEY")` 读取，仓库内无明文 |
| D-011 | ✅ | `evolution_daemon.py` / `self_evolution.py` 可用性 | `python -m py_compile` 验证通过；路由注册和项目扫描器仍引用 |
| D-012 | ✅ | `/evolution/submit` 正式功能定位 | 直接调用 `model_registry.call_model` 跑大模型对话，绕过 IDE 派发 |
| D-013 | ✅ | watchdog / daemon 退避与内存阈值 | `bridge_watchdog.py` 退避 `delay=5 → max_delay=30`、内存阈值（warn 800 MB / kill 1600 MB）、日志 5 MB 滚动 |
| D-014 | ✅ | 浮窗额度命名空间约定 | 按 `ide_key` 隔离（`/api/codex/quota` 等），前端按选中 key 查询，不提前抽象额度注册器 |

---

## 建议核查命令

```powershell
rg -n "MINIMAX|API_KEY|C:\\Users\\mi|F:\\AideLink|F:\\aide|secure_filename|shell=True|json\.dump|json\.load" server AideLink-app
.\scripts\test.ps1 -Tier fast
.\scripts\test.ps1 -Tier standard
.\scripts\test.ps1 -Tier full
```

### 当前已知的测试失败（2026-07-24 重新核查时）

- `test_mcp_install_project_apk.AdbInstallProjectApkTests`：5 项（其中 1 error + 4 failures）—— 与当前 MCP 辅助进程空闲 IDE 选择策略有关
- `test_ide_running_status.IdeRunningStatusTests.test_active_status_combines_presence_and_runtime_busy`：1 failure
- `test_mcp_server.McpServerTests.test_prepare_delegation_is_read_only_and_recommends_open_idle_worker`：1 failure

合计 410 个测试，5 failures / 1 error / 1 skipped；建议跟进修复后再合入主线。
