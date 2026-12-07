# AideLink 技术债清单

> 本文件只维护仍需跟进的技术债。项目状态看 `PROGRESS.md`，AI 规则看 `AGENTS.md`。
>
> 状态：❌ 未完成 / ⚠️ 待核查 / ✅ 已完成
>
> 更新时间：2026-10-08（新增手机批量条件写与完整 OpenCode 接续项；其他技术债保留，未逐项重新验收）

---

## P0 — 安全与稳定性

| ID | 状态 | 技术债 | 位置 | 建议动作 |
|---|---|---|---|---|
| P0-001 | ✅ | MiniMax API Key 仍使用环境变量读取，无明文残留 | `server/` | 已核查：`call_assistant.py` / `config.py` / `free_model_scheduler.py` / `routes/project_routes.py` 均通过 `os.environ.get("MINIMAX_API_KEY")` 读取；仓库内无 `api_key = "..."` 形式的硬编码 |
| P0-002 | ⚠️ | JSON 状态文件写入是否已全部走安全读写 | `server/`、`server/state/` | `json_utils` 已普及（>180 处调用，覆盖 safe_read_json / safe_write_json / atomic_write_json / append_to_json_list / read_json_or_default）。剩余直接 `json.dump/load` 多用于 HTTP 序列化或 `task_runtime.migrate_from_task_context` 等一次性迁移代码，不再写状态文件 |
| P0-003 | ✅ | `evolution_daemon.py` / `self_evolution.py` 当前可用性已确认 | `server/` | `python -m py_compile` 全部通过；`evolution_routes.py` 仍通过 `evolution_bp` 注册；`project_scanner.py` 也保留了两者的展示条目 |
| P0-004 | ⚠️ | 公开发布安全与设备接入验收 | 配对、跨来源请求、媒体与敏感管理接口 | 本轮收紧默认监听与授权，须完成 Android / 手机 Web 配对批准、撤销、切换电脑和代理入口实测；普通 HTTP 不加密传输 |

---

## P1 — 产品化阻碍

| ID | 状态 | 技术债 | 位置 | 建议动作 |
|---|---|---|---|---|
| P1-001 | ⚠️ | 本机路径硬编码是否仍有残留 | 全仓库 | 仓库内文件已不再包含旧私有路径或过时 AI 规则模板；仍需处理本地未跟踪的 `server/_fw_run.py` 运行产物 |
| P1-002 | ⚠️ | 上传安全的真实设备验收 | `upload_store.py`、`routes/phone_routes.py` | 已实现服务端设备身份所有权、私有存储、非图片附件下载、显式预览 / 清理过期未引用附件；仍需配对后的真实设备流程验收 |
| P1-003 | ❌ | `/send` 等耗时链路可能仍同步阻塞 | Server 消息 / 任务链路 | 评估队列化、异步化或状态轮询；`/send/stream` 已提供流式响应但 `/send` 仍同步 |
| P1-004 | ✅ | `/evolution/submit` 当前定位已确认 | `server/routes/evolution_routes.py` | 正式功能：直接调用 `model_registry.call_model` 跑大模型对话，绕过 IDE 派发；不是实验也不是兼容入口 |
| P1-005 | ✅ | 多 IDE 规则文件是否仍重复 | `.github/`、`AGENTS.md`、`CLAUDE.md`、`server/.*rules` | 已统一以 `AGENTS.md` 为唯一项目级 AI 说明；其余入口仅保留短跳转，已删除固定 IDE 归属、强制 Git 操作、串行协作和强制委派规则 |
| P1-006 | ⚠️ | Windows 开启 UAC 时，远程控制管理员 IDE 仍需要用户在 PC 确认系统提权提示 | `server/windows_privilege.py`、Windows 安装器 | 后续评估安装阶段注册受限的高权限交互代理；禁止把任意命令执行暴露给安卓端 |
| P1-007 | ⚠️ | 首次公开发布门槛 | `docs/release/PUBLIC_RELEASE_PLAN.md` | 干净 checkout 构建、全量回归、干净 Win10、签名与第三方许可审核尚需完成；本机开发环境通过不等于新电脑通过 |

---

## P2 — 代码质量与维护成本

| ID | 状态 | 技术债 | 位置 | 建议动作 |
|---|---|---|---|---|
| P2-001 | ⚠️ | JSON 读取逻辑可能仍有重复 | `server/` | 与 P0-002 共用：剩余直接 `json.load/dump` 多为 HTTP 序列化、模型响应解析或一次性迁移代码，已不再写状态文件 |
| P2-002 | ✅ | 桌宠系统与 `mascot.py`/`mascot_tray.py` 已彻底移除 | `server/` | 移除桌宠动画与独立托盘代码及相关素材，降低维护与置顶窗口开销 |
| P2-003 | ❌ | `call_co_workers.py` 串行调用多个 AI | `server/call_co_workers.py` | 增加超时、失败降级，必要时并发；当前仍是裸 `ask_assistant` 串行调用 |
| P2-004 | ⚠️ | 子进程调用退出码/错误处理需复查 | `server/` | 大部分 `subprocess.run/Popen` 已捕获 `stdout/stderr`，但 `bridge_watchdog.py`、`floating_window_app.py` 中部分 `Popen` 仍仅 `DEVNULL`，需结合现有 watchdog 与日志策略复查 |
| P2-005 | ⚠️ | `shell=True` 使用需复查 | `server/` | 仅 `server/routes/ide_routes.py` 的 OpenCode Web 启动 1 处使用 `shell=True`，命令拼接受 `project_dir` 影响；其余均已使用参数列表 |
| P2-006 | ✅ | watchdog / daemon 重启策略已具备退避与阈值 | `server/bridge_watchdog.py` | 退避 `delay=5 → max_delay=30`、内存阈值（warn 800 MB / kill 1600 MB）、日志 5 MB 滚动均已实现 |
| P2-007 | ⚠️ | Android 大文件仍需拆分 | `AideLink-app/` | `ChatScreen.kt` (63KB) / `ChatViewModel.kt` (119KB) / `UiLocatorService.kt` (87KB) / `HomeScreen.kt` (72KB) / `SessionListScreen.kt` (65KB) 仍偏大，优先拆 `ChatScreen/ChatViewModel` |
| P2-008 | ⚠️ | Web 控制台仍有既有初始化错误 | `dashboard.html`、`static/js/config.js` | `qrCodeInstance` 已抽到独立 `qr-modal.js`，无重复声明；`config.js` 的 `loadConfig` 仍直接对 `cfg-flask-host` 等 DOM 元素赋值，建议统一用 `safeAssign` 或加判空 |
| P2-009 | ✅ | 浮窗额度显示策略已约定 | `server/floating_window_app.py` | 命名空间已按 `ide_key` 隔离（`/api/codex/quota`），后端按 key 暴露、前端按选中 key 查询；后续新增第二 IDE 额度时按既定约定落地 |
| P2-010 | ⚠️ | 浏览器扩展依赖 ChatGPT 输入框选择器与页面 DOM | `tools/aidelink-ide-extension/content.js` | 任务完成回填依赖 `#prompt-textarea` / `.ProseMirror` 等选择器，ChatGPT 页面改版可能失效；控制台有「未找到 ChatGPT 输入框」调试日志可定位，需按新版 DOM 更新 `findComposer` |
| P2-011 | ✅ | 单条任务查询与扩展按需回填 | `server/routes/task_routes.py`、`tools/aidelink-ide-extension/background.js` | 已补 `GET /api/tasks/<task_id>`、确定性 404、旧服务回退和异常去重保护；8 项接口与 12 项扩展查询测试通过。减少响应体与无关任务映射，跳过已回填记录；`TaskRuntime.get_task` 仍读取 JSON 整表并线性查找，存储索引未改 |
| P2-012 | ⚠️ | 手机批量任务采用逐项预读与写入，尚无服务端条件写 / 跨项事务 | `static/mobile/mobile-batch.js`、任务接口 | 当前限制项目 / 状态、保留失败选择并停止未确认请求；若需要对其他客户端同时修改提供原子保证，补项目 / 版本条件与幂等写入，避免只依赖前端预读 |
| P2-013 | 暂缓 | 手机 OpenCode 尚未提供完整对话与多服务器适配 | `routes/oc_web_routes.py`、`static/mobile/mobile-tools.js` | 2026-10-08 用户明确优先优化其他手机功能，暂缓扩展 OpenCode。已提供本机服务同源认证、当前项目会话文本读取与显式空会话创建；后续按范围补连接解析、发送 / SSE、工具输出、差异等界面与专用接口。禁止把 PC localhost 或带认证 URL 直接返回手机；其余 App 能力核对见 `docs/MOBILE_APP_PARITY_PLAN.md` |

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
| D-007 | ✅ | 分层测试入口 | `scripts/test.ps1` 提供 fast / standard / full；pytest 纳入 unittest、pytest 风格与根目录路由用例，Node 纳入扩展测试；开发依赖见 `requirements-dev.txt`，最新回归结果见本文件末尾 |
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
rg -n "API_KEY|secure_filename|shell=True|json\.dump|json\.load" server AideLink-app
.\scripts\test.ps1 -Tier fast
.\scripts\test.ps1 -Tier standard
.\scripts\test.ps1 -Tier full
```

### 当前回归基线（2026-10-05）

使用临时桥接状态目录执行完整 Python 回归：674 passed / 17 failed / 1 skipped，另有 255 个 subtests 通过。七月 MCP APK、IDE 运行态与 MCP 经理模式失败本轮未复现，旧 410 项快照不再作为当前基线。

| 测试模块 | 失败数 | 跟进方向 |
|---|---|---|
| `test_media_watcher_web_dispatch.py` | 12 | 核对已移除的 UIA / 原生派发接口、账号定位、Profile 启动、参考图等待时间与测试替身；重复目标标记已修复并通过回归 |
| `test_image_generation_routes.py` | 1 | 核对 ChatGPT 图片工作区 URL 归一化约定 |
| `test_video_workflow_plugin.py` | 2 | 对齐新增 MCP 工具与已移出的媒体同步接口 |
| `test_web_injection_harvest_import.py` | 1 | 核对缺少项目上下文时手动导入的拒绝行为与过期成功断言 |
| `test_web_target_cli_settings.py` | 1 | 使用隔离 manifest 验证扩展选择，避免绑定外部扩展的旧版本常量 |

新增单条查询的 8 项接口测试、75 项扩展 Node 测试，以及扩展启动目录与重复目标标记回归通过；Python / JavaScript 语法检查通过，Android JVM 检查成功（缓存）。`standard` 因 Python 回归失败按设计停止，后续检查独立执行，完整分层验收仍未通过。
