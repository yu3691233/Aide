# AideLink 项目进度

> 所有 IDE 共用此文件。它只记录**当前状态、重要里程碑、正在进行的任务和未解决问题**。
>
> 维护规则：
> - 完成功能后，更新“已完成功能”。
> - 新增或解决 Bug 后，更新“当前未解决 Bug”。
> - 技术债统一维护到 `TECH_DEBT.md`。
> - 长篇变更日志、历史过程和审计细节不再继续追加到本文件。
>
> 最近整理：2026-07-24，完成 TECH_DEBT.md P0/P1/P2/P3 复核与 PROGRESS.md 进行中任务同步（Codex）。

---

## 1. 当前项目状态

AideLink 当前是一个 **PC 端 AI 副驾桥接工具**，由三部分组成：

| 模块 | 当前状态 | 说明 |
|---|---|---|
| Android 客户端 | ✅ 可用，持续重构中 | Kotlin + Compose，通过局域网 / FRP 连接 PC 服务 |
| PC 桥接服务 | ✅ 可用，模块化大部分完成 | Flask 服务，提供消息、截图、任务、IDE 管理等接口 |
| AI 协作层 | ✅ 可用，继续优化 | 支持任务派发、IDE 注入、模型调用、反馈通知等流程 |
| 文档治理 | ✅ 基本完成 | `TECH_DEBT.md` 与 `PROGRESS.md` 已按职责分离；2026-07-24 完成 P0/P1/P2/P3 复核与状态更新 |

### 当前版本：1.0.16（浏览器派发与 Codex 任务隔离 / 2026-09-03）

- **版本号**：`version.json` / `server/version.json` / Android `versionName` = 1.0.16；Android `versionCode` = 85。
- **本次基线**：浏览器账号/Profile 身份与扩展页面绑定收紧，视频抓取按项目进入待分配素材池；网页前置条件或图片上传不可用时保留提示词并禁止误发送；浮窗代码任务保持当前 Codex 会话，ChatGPT 模式切换仅由生图链路使用。
- **Windows 安装方式**：Release 安装包优先；内置 Python 运行时、依赖锁定、安装/卸载自检和单一托盘互斥已纳入发布流程。
- **基线 tag**：`v0.8.0-productization-baseline`
- **用途**：产品化工作（见 `docs/productization/productization-plan.md`）的回滚锚点。任何阶段把功能改坏时，`git checkout v0.8.0-productization-baseline` 可精确回到此基线。
- **基线建立时间**：2026-07-12

---

## 2. 已完成功能

### 2.1 后端 / Server

| 功能 | 主要文件 | 状态 |
|---|---|---|
| Aide 模型切换 API | `phone_chat_bridge.py` `/api/active-models` | ✅ 正常 |
| Aide 对话功能 | `phone_chat_bridge.py` `/evolution/submit` | ✅ 正常 |
| 模型管理 API | `manager.py` `/api/models` | ✅ 正常 |
| 设置 API 与模型设置同步 | `phone_chat_bridge.py`, `SETTINGS_SCHEMA` | ✅ 正常 |
| `model_registry` 集成 | `phone_chat_bridge.py` | ✅ 正常 |
| IDE 扫描器 | `ide_scanner.py` | ✅ 正常 |
| IDE 扫描安全修复 | `ide_scanner.py` | ✅ 正常，不再启动 GUI IDE 进程 |
| Web 媒体流协作与下载归集 | `server/media_watcher.py`, `plugins/video-workflow/` | ✅ P2 插件化：`media_shot` 契约、三个视频 MCP 工具、自动绑定/一键派发与分镜卡片 UI 已迁入插件；Core 保留通用网页目标管理与兼容代理 |
| 桌面 IDE API | `/api/desktop-ides`, `/api/scan-ides` | ✅ 正常 |
| OC Web 停止进程兜底 | `routes/ide_routes.py` | ✅ 正常 |
| Aide 显示名统一 | `routes/*`, `static/*`, `templates/dashboard.html` | ✅ 正常 |
| 任务派发默认直派模式 | `dispatch_utils.py`, `task_runtime.py`, `task_routes.py` | ✅ 正常 |
| 直发消息 / 快捷回复不入任务列表 | `/send`, `/send/stream`, `task_routes.py` | ✅ 正常 |
| 任务反馈手机通知 | `/api/tasks/feedback`, `TaskNotificationHandler.kt` | ✅ 正常 |
| 任务会话历史与反馈可见性 | `/send`, `/api/tasks/feedback` | ✅ 正常 |
| App 任务专属会话与任务编辑模式 | App + Server 任务接口 | ✅ 正常 |
| 目标项目路径分隔符统一 | 项目配置与 `/api/projects` | ✅ 正常 |
| 目标项目 Android 工程与 APK 自动识别 | `android_project.py`, `/api/projects/android/scan` | ✅ 支持根目录/一级子目录、多应用模块与多 APK 变体 |
| 目标项目 APK 安装 | `/api/adb/project-install` | ✅ 仅允许安装已配置项目扫描出的 APK，安装后按 applicationId 启动 |
| Windows 浮窗 APK 待安装队列 | `apk_install_queue.py`、`floating_window_routes.py`、`floating_window_app.py` | ✅ 支持 APK 拖放/选择、元数据解析、离线持久化、多设备目标选择、覆盖更新确认、结果与打开应用；第一版不支持 AAB |
| Windows 浮窗 Android 设备在线态 | `/events/stream`、`/api/devices`、`/api/floating-window/bootstrap`、`floating_window_app.py` | ✅ App 在线只由 SSE 专用心跳续期，普通 API/ADB 活动不冒充 App 在线；设备快照随 bootstrap 自动刷新，USB/mDNS 可归属别名；读取中、无设备、读取失败为独立稳定状态 |
| IDE Key 重命名迁移 | `ide_registry.json` 等关联状态 | ✅ 正常 |
| 桌面 IDE 扫描回归修复 | `ide_scanner.py`, `/api/desktop-ides` | ✅ 正常 |
| IDE 别名 / Key 管理 | `state/ide_aliases.json`、IDE 管理表 | ✅ 正常 |
| IDE 窗口绑定 / 自愈 | `window_binding.py`、IDE 管理页 | ✅ 用户可选择当前窗口，监控优先按持久化进程指纹匹配 |
| IDE 激活后输入框聚焦 | `inject_to_ide.py`、输入框校准配置 | ✅ Trae / AGY 优先直接最大化恢复原生焦点；失败时才按已有校准点点击兜底 |
| 管理员 IDE 自动控制 | `windows_privilege.py`、`ide_process_control.py`、`dispatch_utils.py`、IDE 启停路由 | ✅ 检测窗口完整性级别；派发、启动、关闭按需走受限 RunAs 操作，普通权限 IDE 保持原路径 |
| 上传请求前置限流 | `upload_policy.py`、`routes/phone_routes.py` | ✅ 50 MB 文件上限，请求体解析前拒绝超限请求 |
| Server 分层测试入口 | `tests/server/`、`scripts/test.ps1` | ✅ 410 个单元测试（2026-07-24 核查实际跑到），支持 fast / standard / full |
| 独立提示词生成 API | `prompt_composer.py`、`/api/prompt/compose` | ✅ 支持 MiniMax 截图理解；图片压缩后单次调用，失败自动回退基础模板 |
| IDE 独立适配配置 | `ide_profiles.py`、`defaults/ide_profiles/` | ✅ ChatGPT / AGY 的启动、项目、历史能力按版本化配置加载，可单独检查更新 |
| OpenCode 结构化任务派发 | `opencode_client.py`、`dispatch_utils.py` | ✅ 按当前项目复用或创建会话，通过 `prompt_async` 派发并记录会话 ID |
| MCP 主 IDE 经理模式准备 | `mcp_server.py` | ✅ 生成紧凑任务包与 IDE 候选；优先推荐已打开空闲员工 IDE；保留主 Codex 完成和 Codex 新会话接力；仅在用户明确确认后派发，并阻止代码文件范围冲突 |
| MCP 经理/员工反馈闭环 | `mcp_server.py`、`skills/aidelink-manager-worker/` | ✅ 辅助 IDE 获取限定任务包，成功必须携带 result_ref、失败单独回传；主 IDE 独立验证后才可标记 done；Codex / Trae 安装 MCP 时同步安装协作技能 |
| MCP 快速领取未派发任务 | `mcp_server.py` | ✅ `get_next_aidelink_task` 按创建时间原子领取最旧未派发任务（draft/queued/pending），claim=true 标记 running 并记录执行 IDE，纯本地零额度；`update_aidelink_task` 读写 TaskRuntime，支持 summary/result_ref/退回草稿，旧版存储仅兼容回退 |
| cloudflared Tunnel 控制 | `server/routes/cloudflared_routes.py` | ✅ Tunnel 进程状态与公开健康探测（`/api/cloudflared/status`）；Windows 透明代理下 TLS 探测 curl 优先、urllib 回退 |
| IDE 可见运行态识别 | `dispatch_utils.py` | ✅ 仅将拥有可见窗口的目标 IDE 可执行文件视为已打开，排除 minimax-mcp 等同名辅助进程 |
| ChatGPT → Codex 紧凑接力探针 | `plugins/aidelink-handoff/`、`.agents/plugins/marketplace.json` | ✅ 八字段接力包、UTF-8 深链、解码完整性、长度矩阵和复制兜底；只预填不自动发送，普通 Chat 插件可见性仍按客户端实测 |
| MCP 委派任务证据死锁恢复 | `task_monitor.py`、`mcp_server.py` | ✅ `result_ref_required` 的只读/空文件范围任务不再被旧提交自动完成；合法代码提交自动携带 `commit:` 证据；历史 `pending_test + result_ref=null` 可安全补报或失败释放，已有证据禁止覆盖 |
| MiniMax Code 定位为 Skill-only 员工 | `routes/ide_routes.py`、`static/js/config.js` | ✅ 移除虚假 MCP 安装支持：`/api/ide/install-mcp` 不再为 `minimax` 写入任何 mcp.json，返回 `success:false` 与明确非永久性提示；IDE 管理卡片对 MiniMax 改为不可点击的 🧩 Skill 模式 标签。MiniMax Code 不参与 AideLink MCP 自动任务闭环，任务和结果由用户人工转发；未来官方开放第三方 MCP 后再重新验证接入 |
| Windows 浮窗统一 DPI 布局 | `floating_window_geometry.py`、`floating_window_app.py` | ✅ 使用 Per-Monitor V2 与连续 DIP 模型；窗口按工作区和 DPI 自适应，控件只按真实 DPI 缩放，跨屏自动重建常驻 UI，不再维护 1080p/2K/4K 特例 |

| 剪切板历史双向打通（去重顶置 + 100 条上限 + Pin + 规则清理） | `shared_runtime.py`, `routes/phone_routes.py`, `script_0.js`, `BridgeMessageApi.kt`, `MessageModels.kt`, `ChatViewModel.kt` | ✅ 原有重复项合并为一条并置顶；100 条非置顶上限；Pin 项不受限制；新增 Web 端按规则清理/分类筛选/Pin 切换；自动分类 code/prompt/link/text；Android 端 ChatViewModel 新增 togglePinClipboard 与 cleanClipboardHistory |
### 2.2 Android 客户端

| 功能 | 主要文件 | 状态 |
|---|---|---|
| 设置页面 Aide 模型选择 | `SettingsScreen.kt` | ✅ 正常 |
| Aide 专屏对话功能 | `AideLinkTabScreen.kt` | ✅ 正常 |
| 桌面 IDE 选择和扫描 | `SettingsScreen.kt` | ✅ 正常 |
| Aide 显示名统一 | `strings.xml`, `MainScreen.kt`, `ChatScreen.kt`, `ChatViewModel.kt` | ✅ 正常 |
| 目标项目列表删除与服务器切换刷新 | `BridgeApi.kt`, `SettingsScreen.kt` | ✅ 正常 |
| 聊天屏幕首批组件拆分 | `ChatStatusCards.kt`, `ChatFileUtils.kt`, `ZoomableLiveMonitorDialog.kt` | ✅ 正常 |
| 聊天 bitmap 工具拆分 | `ChatBitmapUtils.kt`, `ChatViewModel.kt` | ✅ 正常 |
| 任务提示词内容解析抽离 | `ChatTaskPromptUtils.kt`, `TaskListPanel.kt`, `ChatViewModel.kt` | ✅ 正常 |
| App 端对话发送回归修复 | `ChatViewModel.kt` 等 | ✅ 正常 |
| App 端启动 IDE 与输入栏修复 | 桌面 IDE 页、输入框 | ✅ 正常 |
| 启动目标无闪切 | `ChatViewModel.kt` | ✅ 并行读取 IDE 列表与运行状态，首次渲染直接选择唯一运行 IDE |
| 任务专属会话与修改模式 | `ChatScreen.kt`, `ChatViewModel.kt` | ✅ 正常 |
| Android JVM 测试基线 | `app/src/test/` | ✅ 16 个任务解析、启动目标和 ADB 端口测试 |
| Root 无线 ADB 固定端口 | `WirelessAdbManager.kt` | ✅ Root 优先 5555，非 Root 保留系统随机 TLS 端口 |
| 监控失配友好提醒 | `ScreenMonitorPanel.kt` | ✅ 提示用户前往 Web IDE 管理重新绑定窗口 |
| 边距调整跨显示器提交保护 | `ChatViewModel.kt`, `MonitorIdentityUtils.kt` | ✅ 应用裁剪前重新校验窗口显示器，变化时阻止旧配置误写并切换确认 |
| 悬浮窗独立提示词生成 | `UiLocatorService.kt` | ✅ 自动附当前屏幕截图，MiniMax 识别组件后生成并复制到剪贴板 |
| Android 项目辅助设置页 | `SettingsScreen.kt`, `SettingsScreenContent.kt`, `BridgeApi.kt` | ✅ 目标项目识别、APK 列表、重新扫描与局域网安装 |
| 灵感创建兜底 | `ChatViewModel.kt`, `OfflineTaskCache.kt` | ✅ 未成功创建/派发时统一保存为当前项目的本地灵感；选择 IDE 后同步派发，失败则继续保留 |
| 项目级灵感与跨 IDE 任务筛选 | `OfflineTaskCache.kt`、`TaskListPanel.kt`、`ChatViewModel.kt` | ✅ “全部”展示当前项目所有 IDE 任务；本地灵感按项目隔离且不绑定 IDE，派发时再选择目标；卡片标题显示项目名，版本优先显示 AideLink 版本 |
| 项目与 IDE 功能入口收敛 | `ChatScreen.kt`、`ChatDialogs.kt` | ✅ 左上角统一切换 AideLink 当前项目；IDE 下拉只切目标，独立弹窗负责启动、关闭、项目、历史和适配功能 |
| OpenCode 统一会话入口 | `MainScreen.kt`、`SessionListScreen.kt`、`OpenCodeApi.kt` | ✅ 用户侧合并桌面/Web 身份，旧 `oc` 自动迁移；主页显示并自动刷新会话列表，输入首条消息后创建会话并进入官方 Web；兼容 OpenCode 1.17.4 的项目目录查询参数 |
| 无线调试快捷开关 | `WirelessAdbShortcutActivity.kt`、`WirelessAdbTileService.kt`、`ConnectionService.kt` | ✅ 支持桌面与系统快速设置磁贴；点击显示启停动画并更新名称/图标，同时确保 AideLink 前台连接服务启动并恢复设备心跳 |

### 2.3 管理面板 / Web

| 功能 | 主要文件 | 状态 |
|---|---|---|
| 模型管理页面 | `manager.py` | ✅ 正常 |
| 添加 / 编辑模型弹窗 | `manager.py` | ✅ 正常 |
| Web / Android 通用组件名称词典 | `dashboard.html`, `core.js`, `ui-dictionary.js` | ✅ 229 项，支持中英文名称和用途搜索 |
| FRP 配置模块化 | `config.js`, `frp.js`, `dashboard.html` | ✅ 正常 |
| 浏览器组件提示词侧栏 | `tools/component-locator/locator-extension/` | ✅ Ctrl+点击提取组件语义，直接生成、选择并复制提示词 |
| 浏览器插件任务包监听与回填 | `tools/component-locator/locator-extension/` | ✅ 识别 `<T>` 简化任务包（兼容旧 JSON 格式、优先新格式）创建草稿；任务完成/失败后自动回填 ChatGPT 输入框（60s 轮询，每任务只回填一次） |
| 浏览器 `<AIDE>` 指令协议 | `tools/component-locator/locator-extension/`、`server/routes/browser_command_routes.py` | ✅ 三层保护（启动历史基线 + 唯一 command_id + 服务端原子幂等）；整条消息严格匹配；支持 status / dispatch_next / complete_current / auto_dispatch，一次性动作对象不唯一时拒绝执行 |
| 插件自动化执行设置 | `locator-extension/sidepanel.*`、`content.js`、`background.js`、`server/routes/task_routes_workflow.py` | ✅ 侧栏三开关（自动派发 / 成功回执 / 失败回执，默认关闭）；创建即派发走 `POST /api/tasks/<id>/dispatch`；回执按状态一致性自动发送，失败记录 `aidelinkAutoExecLog` 并回退手动 |
| IDE 输入框可选校准 | `static/js/config.js`、`screenshot_engine.py`、`inject_to_ide.py` | ✅ 可按 IDE/显示器选择启用，按归一化区域在派发前点击聚焦 |
| IDE 校准流程与手机截图对齐 | `static/js/config.js`、`ide_routes.py`、Android `ChatScreen.kt` | ✅ 恢复启动/最大化/确认后截图；持久显示截图框和输入框框；手机端使用同一裁剪区域 |

---

## 3. 当前进行中的任务

### 高优先级

| ID | 任务 | 负责 | 状态 |
|---|---|---|---|
| P-TEST-001 | 修复 2026-07-24 跑测时发现的 6 个失败 / 错误（`test_mcp_install_project_apk`、`test_ide_running_status`、`test_mcp_server`），并继续按 `scripts/test.ps1` + `tests/server/` 扩充 IDE Key 迁移与 API 契约测试 | 便宜 Agent / 待分配 | 🔄 进行中（基线 410 项，6 项待修） |

### 中优先级

| ID | 任务 | 负责 | 状态 |
|---|---|---|---|
| P-ANDROID-001 | 继续拆分巨型 `ChatScreen` (63KB) / `ChatViewModel` (119KB) / `UiLocatorService` (87KB) / `HomeScreen` (72KB) | Trae / 待分配 | ⏳ 待开始 |
| P-SERVER-001 | 清理本地未跟踪的运行产物残留（`server/_fw_run.py`、`_debug.py`、`_debug_truncated.py`、`state/_fw_*.log`、`state/_debug_monitor.log`、`state/_tmp_devices.json`）与 Git 跟踪中的 `minimax_test.py` / `minimax_test_m3.py` | 待分配 | 🔄 部分完成（`.gitignore` 覆盖到位） |
| P-SERVER-003 | 分批为 bare `except Exception:` 增加日志或更具体异常处理 | 待分配 | 🔄 部分完成（当前 347 处 bare / 253 处带 `as e`，分布在 100+ 文件） |
| P-SERVER-004 | 清理旧版 IDE 规则、桥接绝对路径与强制 Git/委派流程；统一以 `AGENTS.md` 为唯一项目级 AI 说明 | 已完成（含 `server/EVOLUTION_GUIDE.md` 等 6 份历史协议一并删除） | ✅ 已完成（2026-08-04） |

### 低优先级

| ID | 任务 | 负责 | 状态 |
|---|---|---|---|
| P-DOC-002 | 建立历史归档文档或 CHANGELOG，承接旧版 `PROGRESS.md` 的长变更日志 | 待分配 | ⏳ 待开始 |
| P-DOC-003 | 评估 `/send` 同步阻塞与 `/api/upload` 鉴权 / 文件过期清理（见 `TECH_DEBT.md` P1-002 / P1-003） | 待分配 | ⏳ 待评估 |

---

## 4. 当前未解决 Bug

当前没有已确认且未解决的编译阻塞 Bug。Server 测试基线扩至 410 项后，仍有 6 个失败 / 错误需要跟进修复（不是产品 Bug，是测试代码或辅助 IDE 选择策略问题，详见 `TECH_DEBT.md` 末尾"当前已知的测试失败"）：

- `test_mcp_install_project_apk`：5 项（1 error + 4 failures），与当前 MCP 辅助进程空闲 IDE 选择策略有关
- `test_ide_running_status`：1 failure，状态聚合判定
- `test_mcp_server`：1 failure，`prepare_delegation` 推荐的空闲 IDE 不符合新期望

> B3 已于 2026-07-10 通过 Android JVM 测试和 `assembleDebug` 重新验证；旧记录中的 B1 到 B13 均已关闭。

---

## 5. 当前重构计划

### 5.1 Server 端模块化

当前状态：**大部分完成**。

| 步骤 | 任务 | 状态 |
|---|---|---|
| 1.1 | 提取共享函数到 `dispatch_utils.py` | ✅ 完成 |
| 1.2 | 提取截图引擎到 `screenshot_engine.py` | ✅ 完成 |
| 1.3 | 新建 Blueprint（ui_locator / evolution / oc_web） | ✅ 完成 |
| 1.4 | 迁移 monolith 路由到 Blueprint | ✅ 完成 |
| 1.5 | 删除重复路由 | ✅ 完成 |
| 1.6 | 状态文件迁移到 `state/` | ✅ 完成 |
| 1.7 | 统一 JSON 读写使用 `json_utils` | ✅ 完成 |
| 1.8 | 消除重复代码（mascot、read_history） | ✅ 完成 |

历史记录显示：`phone_chat_bridge.py` 已从约 1829 行减少到约 256 行。

### 5.2 Android 端模块化

当前状态：**大部分完成，剩余大屏幕 / 大 ViewModel 拆分**。

| 步骤 | 任务 | 状态 |
|---|---|---|
| 2.1 | 提取 DTO 到 `domain/model/bridge/` | ✅ 完成 |
| 2.2 | 拆分 `BridgeApi` God class | ✅ 完成 |
| 2.3 | 合并 `ServerRepository` + `IdeServerRepository` | ✅ 完成 |
| 2.4 | 清理未使用依赖 | ✅ 跳过，历史记录显示依赖仍在使用 |
| 2.5 | 清理死代码 | ✅ 完成 |
| 2.6 | 拆分巨型 `ChatScreen` / `ChatViewModel` | ⏳ 待做 |

---

## 6. 技术债入口

技术债不再在本文档中展开，统一查看：

- `TECH_DEBT.md`

当前重点包括：

| 方向 | 说明 |
|---|---|
| 安全 | 重新核查 API Key、命令注入、上传路径、安全默认值 |
| 可维护性 | 清理 bare `except Exception:`、重复代码、大文件 |
| 仓库卫生 | 清理运行时文件、日志、截图、缓存、备份脚本 |
| 文档一致性 | 精简 `AGENTS.md`，确保技术债与进度不重复维护 |

---

## 7. 历史记录处理规则

旧版 `PROGRESS.md` 曾长期承担变更日志、Bug 清单、审计记录和任务列表四种职责，导致文档膨胀且状态混乱。

从 2026-07-09 开始：

- 当前状态写在本文件。
- 技术债写在 `TECH_DEBT.md`。
- AI 协作规则写在 `AGENTS.md`。
- 后续如需保留详细历史，另建 `CHANGELOG.md` 或 `docs/history/`，不要继续把长日志追加到 `PROGRESS.md`。

---

## 8. 最近更新

| 日期 | 更新 | 执行方 |
|---|---|---|
| 2026-09-03 | 浏览器账号/Profile 精确绑定、扩展版本热更新检测、视频抓取去重与项目待分配导入完成；网页条件不满足时安全抑制发送；修复浮窗向 Codex 派发时误切 ChatGPT，版本升级至 1.0.16（versionCode 85） | Codex |
| 2026-08-18 | 手机端服务器添加弹窗支持类型选择（局域网 / 阿里云 FRP / Cloudflare 隧道 / 自定义），按类型智能适配端口（域名穿透默认无需填端口）；云服务器与 Cloudflare 隧道多通道容灾切换；版本升级至 1.0.14 | Codex |
| 2026-08-04 | 浏览器插件新增自动化执行设置：侧栏「自动化执行」三开关（自动派发 / 成功回执 / 失败回执，默认关闭）；任务创建成功即自动派发（新增 `POST /api/tasks/<id>/dispatch`），回执按状态一致性与子开关自动发送到当前 ChatGPT 会话；自动执行失败记录 `aidelinkAutoExecLog` 并回退手动；parser 测试扩至 60 项，server 新增 5 项派发接口测试 | Codex |
| 2026-08-04 | 优化 `<AIDE>` 指令解析时机：改为文本快照对比 + 稳定静默（800ms）后才解析，流式增量不再误判 `not_whole_message`；settle 读取最新文本替代旧快照重试，安全策略（基线/整条匹配/本地记录/服务端幂等）保持不变 | Codex |
| 2026-08-04 | 浏览器插件新增 `<AIDE>` 操作执行指令协议：三层保护（启动历史基线过滤、唯一 command_id + 本地执行记录、服务端 `/api/browser-command` 原子幂等）；整条消息严格匹配防误识别代码块/示例；支持 status / dispatch_next / complete_current / auto_dispatch 指令；server 新增 12 项指令端点测试，parser 测试扩至 54 项 | Codex |
| 2026-08-04 | MCP 新增快速领取未派发任务（`get_next_aidelink_task` 原子领取 + `update_aidelink_task` 读写 TaskRuntime）；cloudflared 公开健康探测在 Windows 透明代理下改 curl 优先，并修复 `-o NUL` 在 MSYS 环境落盘问题；文档同步：版本号恢复 1.0.12，PROGRESS 补齐 cloudflared / MCP 领取条目 | Codex |
| 2026-08-03 | cloudflared Tunnel 控制与公开健康探测上线（`/api/cloudflared/status`、`verify_cloudflared_route.py`） | Codex |
| 2026-08-04 | 浏览器扩展统一品牌：名称 AideLink、官方图标、版本 2.2.1；扩展目录新增 README | Codex |
| 2026-08-04 | ChatGPT 任务包监听升级：新增 `<T>` 简化格式（兼容旧 JSON、优先新格式、正文精简）；任务完成/失败自动回填 ChatGPT 输入框（60s 轮询、每任务一次）；解析与回填测试扩至 44 项 | Codex |
| 2026-08-02 | Windows 浮窗新增可持久化 APK 待安装队列：无设备时也可拖入并解析，设备授权后由用户选择目标安装；同包名覆盖更新二次确认，文件缺失可重新选择，完成后可打开应用或关闭任务 | Codex |
| 2026-08-02 | 修复浮窗把已授权 USB/mDNS ADB 设备误报离线：`/api/devices` 在 IP 匹配外补充保存 serial 与唯一 model 身份匹配；无 App 心跳但 ADB 可用时显示“ADB 在线”，无真实握手仍保持离线 | Codex |
| 2026-08-02 | 修复浮窗 Android 状态不自动刷新和“正在读取设备”无限卡住：统一 `/api/devices` 与 bootstrap 设备快照，App 心跳变化会触发模型重绘；兼容回退请求在失败/超时时清除 loading、显示错误并允许点击重试 | Codex |
| 2026-08-02 | 收紧 App 在线证据：普通设备 API/截图/ADB 上报不再续期浮窗 App 在线，仅 `/events/stream` 的实际 SSE 心跳写入专用时间表；Android SSE 启动前同步设备身份并携带 IP/serial 请求头，代理/FRP 场景也能正确上线与过期降级 | Codex |
| 2026-07-30 | 修复连接内部状态已清空但 Tk 状态控件仍残留“正在连接 AideLink 服务”的竞态：每次成功 bootstrap 都直接核对当前可见控件文字并清除陈旧连接提示 | Codex |
| 2026-07-30 | 修复浮窗重启后额度长期显示 `--%`：10 分钟防重复刷新窗口内不再直接跳过，而是读取服务端额度缓存；缓存周期过期后才强制刷新额度 | Codex |
| 2026-07-30 | 进一步修复 Windows 浮窗跨屏点击 IDE 闪烁与连接提示残留：相同置顶状态不再每 500ms 重写 Z 序；任何成功 bootstrap 响应都会显式结束连接占位状态，不再依赖模型变化或完整重绘 | Codex |
| 2026-07-30 | 修复 Windows 浮窗跨屏后从浮窗点击回 IDE 时短暂消失再显示：浮窗自身获得焦点时保持上一轮有效 IDE 置顶状态，仅切到真正的非 IDE 应用时取消置顶 | Codex |
| 2026-07-30 | 修复 Windows 浮窗跨显示器重建后 Codex 额度回退为 `--%`，以及服务重启/恢复与 UI 重建交错时“正在连接 AideLink 服务”状态残留；额度与连接状态现由应用状态显式恢复 | Codex |
| 2026-07-30 | Windows 浮窗改为 IDE 上下文模式：仅当前台窗口属于已启用且运行中的 IDE 时置顶；仅启动一个 IDE 时自动跟随其所在显示器，多个 IDE 同时运行时保留用户手动位置；拖动/跨屏定位不再隐式改写 Z 序 | Codex |
| 2026-07-29 | Windows 浮窗新增可持久化精简模式：标题栏按钮一键切换；精简时只显示最后更新的一条待派发任务和输入区，无待派发任务时仅保留标题与输入区；恢复时还原原窗口高度 | Codex |
| 2026-07-29 | 修复 Windows 浮窗重启后固定回到左上角：初始化期间隐藏窗口，使用保存坐标作为 Tk 请求位置，并在窗口映射后通过 Win32 坐标复核；新增启动位置回归测试并完成真实进程重启验证 | Codex |
| 2026-07-28 | 修复无线调试桌面/磁贴入口只切换 ADB、未启动 ConnectionService，导致 AideLink 无实时 IP 心跳 | Codex |
| 2026-07-28 | 无线调试动画新增别名、设备 IP:端口和服务端信息；开启后同步 ADB 连接信息到 Windows 剪贴板；MCP 对历史 IP 优先选择实时活跃地址 | Codex |
| 2026-07-28 | 托盘新增 DevSpace 启停入口；Flask 重载后可接管外部 DevSpace/专用 FRPC，主 FRP 仅匹配项目内配置路径 | Codex |
| 2026-07-28 | 完善无线调试快捷开关：新增切换动画、启停双图标与动态名称，修复快速设置磁贴点击无效 | Codex |
| 2026-07-26 | Android 无线调试新增桌面快捷方式和系统快速设置磁贴，统一按当前状态切换开启/关闭 | Codex |
| 2026-07-09 | 将 `PROGRESS.md` 从长日志重构为当前状态文档 | ChatGPT / DevSpace |
| 2026-07-09 | 建立 `TECH_DEBT.md`，将技术债从进度文档中分离 | ChatGPT / DevSpace |
| 2026-07-09 | 验证 DevSpace 读、写、编辑、Bash、`rg` 能力 | ChatGPT / DevSpace |
| 2026-07-10 | 完成文档职责整理并关闭 P-DOC-001 | Codex |
| 2026-07-10 | 版本统一到 0.7.12（versionCode 47） | Codex |
| 2026-07-10 | 建立 fast / standard / full 测试入口，新增 10 个 Server 与 3 个 Android 测试 | Codex |
| 2026-07-10 | 上传大小限制前移到 Flask 请求解析阶段；full 测试通过 | Codex |
| 2026-07-10 | 兼容 Codex 升级后的 ChatGPT 窗口标题，并消除 OpenCode 到 Codex 的启动闪切 | Codex |
| 2026-07-10 | 修复 WRITE_SECURE_SETTINGS 抢先返回随机端口；手机恢复 Root 5555，平板保持随机端口 | Codex |
| 2026-07-10 | 完成通用 IDE 窗口绑定、自愈匹配、Web 校准和 App 失配提醒 | Codex |
| 2026-07-10 | 优化 AideLink 日志 bug 扫描：5 次门槛、增量扫描、扩展假阳性名单、拆 `/api/admin/scan_bugs`；修复 `CURRENT_TASK.md` ID 渲染；TRAE 注入改为激活后直接 `Ctrl+V` | Codex |
| 2026-07-10 | 版本升级到 0.7.13（versionCode 48） | Trae |
| 2026-07-11 | 完成独立 AI 提示词第一版：统一低额度接口、浏览器插件直接复制、Android 悬浮窗直接生成与复制 | Codex |
| 2026-07-11 | 验证 MiniMax-M3 多模态截图理解并接入 Android 悬浮窗提示词生成 | Codex |
| 2026-07-14 | Android 任务列表新增“离线任务”选项卡；该页输入框直接创建本地任务，不依赖网络状态或写入聊天记录 | Codex |
| 2026-07-14 | 取消可见失败任务状态；未成功提交的任务统一保存在手机本地，离线任务点击后尝试同步派发，成功进入进行中、失败继续留存本地 | Codex |
| 2026-07-14 | 修复任务派发后像是消失：所有派发入口成功后自动切到“进行中”；移除 App 过期项目路径的重复过滤，返回聊天页时刷新当前目标项目与任务 | Codex |
| 2026-07-14 | 修复任务卡片异步生成标题时 IDE 标签从右上角跳到中间；左侧状态/标题固定占剩余空间，IDE 标签保持尾部对齐 | Codex |
| 2026-07-14 | 统一聊天页临时提示生命周期：所有 `toastMessage` 横幅 3 秒自动消失并提供关闭按钮，移除分散延时避免旧提示误清新提示 | Codex |
| 2026-07-14 | 修复 Windows 桌面快捷方式缺失：正式安装默认勾选，一键安装完成后主动创建 | Codex |
| 2026-07-11 | 将快速安装扩展为目标 Android 项目 APK 自动发现、选择和安装；设置“工具”页改为“Android” | Codex |
| 2026-07-11 | 修复任务列表将缺少 `task_type` 的历史/新任务误判为聊天并全部过滤；恢复 49 条任务和新增后可见性 | Codex |
| 2026-07-11 | 修复边距调整期间目标窗口换屏后裁剪配置误写到旧显示器；提交前重新校验并保留调整页 | Codex |
| 2026-07-11 | 修复启动 IDE 运行态接口超时：单次进程快照替代逐 IDE 重扫，排除 OC Web，并统一唯一运行 IDE / 上次 IDE / Aide 兜底规则 | Codex |
| 2026-07-12 | IDE 管理新增唯一“主 IDE”角色；多个 IDE 同时运行时 App 优先进入运行中的主 IDE，并为后续协作编排提供稳定角色字段 | Codex |
| 2026-07-12 | AideLink MCP 新增 `ask_aide`，主 IDE 可直接调用 Aide 做分析或轻量委派；修复自动模型别名解析为伪模型 key | Codex |
| 2026-07-12 | Web 校准新增可选输入框区域标记；启用后任务派发会按客户区比例点击聚焦，未启用保持原逻辑 | Codex |
| 2026-07-12 | 修复校准流程跳过启动确认、已保存截图框不重绘及手机监控裁剪区域不对齐 | Codex |
| 2026-07-13 | 去重 TaskRuntime 超时扫描线程、共享任务状态锁；修复设置页 GlobalScope 和悬浮窗服务作用域泄漏；安装器端口参数持久化 | Codex |
| 2026-07-13 | 完成 Windows 安装包流水线：Embedded Python、锁定依赖、staging 验证、Inno Setup 编译、安装/卸载烟囱测试；托盘保证单实例 | Codex |
| 2026-07-14 | 工具箱界面清单改为 Web / Android 通用组件词典，移除对 AideLink 现有页面的依赖并增加搜索 | Codex |
| 2026-07-14 | 修复 Web 校准截图全白：补齐 Windows Graphics Capture 依赖、兼容不支持切换捕获边框的系统，并识别 PrintWindow 黑/白空图后回退 | Codex |
| 2026-07-14 | 修复全新安装自动扫描不到 IDE：加入公共默认 IDE 注册表模板，空状态首次扫描时自动初始化 | Codex |
| 2026-07-14 | Codex 桌面扫描改为识别并显示 ChatGPT 主程序，避免误选无界面的 codex.exe 后端 | Codex |
| 2026-07-14 | Web 校准 WinRT 捕获跳过窗口恢复/最大化后的空白首帧，连续空白时自动触发屏幕截图兜底 | Codex |
| 2026-07-15 | 版本升级到 0.9.14（versionCode 67） | Trae |
| 2026-07-15 | 完成当前版本 IDE 入口收敛：ChatGPT 项目/历史能力、独立 IDE 功能弹窗、OpenCode 单一目标与原生会话入口；OpenCode 任务改走正式会话 API | Codex |
| 2026-07-15 | 修复 OpenCode 原生“打开项目”被锁在用户目录：支持探测并切换 Windows 盘符、输入绝对路径，返回上级与搜索范围兼容跨盘目录 | Codex |
| 2026-07-15 | OpenCode 主界面改为会话列表；输入栏的发送动作改为“创建会话”，输入内容作为首条消息后直达官方 Web 会话，同时保留加入任务与任务列表切换 | Codex |
| 2026-07-16 | 修复截图监控内存增长：WinRT/GDI/PIL 截图资源在 JPEG 编码后立即释放，截图请求串行化；Android 监控移除未使用的重复全图解码并回收缩放前 Bitmap | Codex |
| 2026-07-16 | 完成 MCP 主 IDE 经理模式最小闭环：紧凑任务包、打开空闲 IDE 推荐、主 Codex / Codex 新会话选项、显式确认派发、文件范围冲突保护和 result_ref 优先回传契约 | Codex |
| 2026-07-16 | 修复 MiniMax MCP 辅助进程误报 IDE 已打开；完善 AideLink 经理/员工技能、Trae Solo CN 安装、证据回传、失败回传及主 IDE 验证完成闭环 | Codex |
| 2026-07-19 | 统一三端任务状态与平台标记，完善紧凑浮窗、FRP 生命周期、待测试反馈及任务编辑流程；版本升级到 1.0.3（versionCode 74） | Codex |
| 2026-07-19 | 任务派发 fallback：未分配任务在所有 IDE 视图显示，浮窗创建任务指派当前选中 IDE；新增 Codex 周配额徽章（5 分钟轮询 + 点击刷新） | Trae |
| 2026-07-19 | 修复 Codex desktop IDE 探测：改用 PowerShell Get-AppxPackage 查询 WindowsApps 路径，无需管理员权限 | Trae |
| 2026-07-19 | 修复 wake_screen 误触 manager 重启：移除鼠标右键 + Enter 组合，仅保留 SetThreadExecutionState + 鼠标相对移动 | Trae |
| 2026-07-19 | 修复关显示器后派发失败：ensure_screen_unlocked 改为无条件调用 wake_screen；新增 App 关闭显示器功能与 /screen/off 端点 | Trae |
| 2026-07-19 | 修复方向锁定被关闭：server 安装后用 monkey 启动 App 会注入系统事件触发旋转，改用 cmd package resolve-activity + am start；版本升级到 1.0.4（versionCode 75） | Trae |
| 2026-07-24 | 浮窗跨屏稳定性：手工调整大小落盘改为占显示器工作区比例（跨屏同比例）、拖动闪退改为 after_idle 延迟重建 UI、`SetWindowPos` 句柄失效用 `IsWindow` 校验、resize 按钮空白修复、状态栏跨屏重建保留、退出 resize 后标题栏拖动保留；Server 测试 89 通过；版本升级到 1.0.10（versionCode 81） | Codex |
| 2026-07-24 | 重新核查 `TECH_DEBT.md` P0/P1/P2/P3 与 `PROGRESS.md` 进行中任务：关闭 P-AUDIT-001 / P-SERVER-002（merge_daemon.py 已用 `shell=False`），合并 P-SERVER-003 / P-SERVER-004，新增 P-DOC-003；TECH_DEBT 关闭 P0-001 / P0-003 / P1-004 / P2-006 / P2-009，新增 D-010~D-014；Server 测试基线更新到 410 项（仍有 6 个失败/错误，跟进中） | Codex |
| 2026-07-23 | 项目界面地图接入运行态优先采集：Android 复用 UiAutomator，Windows 使用 UI Automation/原生控件树并回退源码扫描；浮窗组件定位可直接消费运行态边界与标识 | Codex |
| 2026-07-23 | 浮窗创建任务改为项目级“修改目标池”：组件可长期保留、一键插入底部输入框；智能提示词按钮在未选目标时先从地图推荐候选，选定后再按需优化表达 | Codex |
```
