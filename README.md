# AideLink

> PC 端 AI 副驾桥接工具：把 Android 手机、PC 桥接服务和桌面 AI/IDE 工作流连起来。

## 项目入口

| 路径 | 说明 |
|---|---|
| `AideLink-app/` | Android 客户端，Kotlin + Compose |
| `server/` | PC 桥接服务，Python Flask |
| `server/routes/` | 消息、截图、任务、IDE 管理等路由 |
| `tools/aidelink-ide-extension/` | 浏览器扩展（任务包监听、`<AIDE>` 指令协议、自动化执行开关） |
| `packages/` | 外部或实验集成，修改前先看子目录说明 |
| `docs/` | 详细文档，部分历史文档可能需要核查时效 |

## 核心能力

- 手机与 PC 之间的消息、截图、剪贴板桥接。
- 通过 PC 服务管理桌面 IDE、任务队列和 AI 派发流程。
- Android App 作为移动控制入口。
- 手机 Web / PWA 提供 IDE 监控与任务工作区，项目选择放在设置中，可添加到 iPhone 主屏幕。
- 支持 AideLink MCP 辅助设备发现、安装、启动、日志获取和验证。
- 浏览器扩展（`tools/aidelink-ide-extension/`）：网页组件定位提示词，在 ChatGPT 网页捕获任务包创建草稿，任务完成后自动回填结果，提供 `<AIDE>` 指令协议与自动化执行开关。

## 快速开始

### PC 端

普通用户使用 Windows x64 的 `AideLink-Setup.exe`，安装包自带 Python、Tcl/Tk 和 Python 运行依赖，不需要预装 Python 或 Git，也不在安装时联网执行 pip。安装后从开始菜单或桌面快捷方式启动，再打开本机管理页面 `http://127.0.0.1:5000`，点击“首次使用”检查项目和 IDE，并手动验证首条任务。

安装包发布入口为 [GitHub Releases](https://github.com/yu3691233/Aide/releases)。本轮是公开发布准备，新增改动尚需完成发布验收；此前 1.0.16 本机测试结果不代表本轮修改后的 EXE 已通过。请使用明确标注版本并附校验和的发布资产。

| 环境 / 能力 | 要求与边界 |
|---|---|
| Windows 安装器 | Windows 10 / 11 x64；安装器拒绝 32 位及 ARM64；干净 Windows 10 仍待实机验收 |
| 本机管理与二维码 | 资源随包提供；不依赖外部 CDN |
| Android App / 手机 Web | 电脑开启局域网监听，手机与电脑网络可达，并在电脑批准配对 |
| ADB 调试 / APK 安装 | 可选，需要另行准备 Android Platform Tools；缺失不影响手机网络连接 |
| AI 模型 / 网页 AI / 远程隧道 | 按功能自行配置账号、工具和网络；不保证国内网络可达 |

安装版数据保存到 `%LOCALAPPDATA%/AideLinkData/<安装标识>`。升级保留数据，卸载默认也保留；选择清除时会提示删除范围。外部项目文件夹不属于卸载清理范围。完整说明见 [安装文档](installer/README.md) 和 [可选依赖](docs/release/OFFLINE_COMPONENTS.md)。

开发者或需要调试源码时，再使用以下方式：

```powershell
# 在仓库根目录安装运行时依赖
python -m pip install -r server/requirements.txt

# 启动桥接服务
cd server
python start_services.py
cd ..
```

开发与测试依赖在仓库根目录安装：`python -m pip install -r requirements-dev.txt`。该文件包含服务依赖和 pytest；测试入口见 [`scripts/README.md`](scripts/README.md)。

完整安装、校验、升级和卸载说明见 [`installer/README.md`](installer/README.md)。

### Android 端

普通用户使用与服务端版本对应的发布 APK。首次连接在手机申请配对，再到电脑批准；旧的免配对状态不再作为授权。源码开发者可在 `AideLink-app/` 构建 debug APK：

```powershell
cd AideLink-app
.\gradlew.bat assembleDebug --no-daemon
```

### iPhone / 手机浏览器

先在电脑设置中启用局域网监听并重启服务，再用 Safari 打开电脑连接地址下的 `/mobile/`，发起配对并在电脑批准。可选择“分享 → 添加到主屏幕”，之后点击桌面图标进入。远程首页进入手机界面，电脑管理面板仅允许本机访问；`/?desktop=1` 不会跳过授权。普通 HTTP 不加密流量，跨网络使用需另行配置受信任的 HTTPS 或私有网络入口。

手机网页使用单一 IDE 工作区：顶部选择项目与 IDE，上方显示电脑窗口监控，下方切换任务 / 记录，底部输入工具提供剪贴板、附件和本机离线随记。任务详情可编辑、选择目标并手动派发；离线或发送失败保留输入，不自动重发。聊天历史沿用服务器按 IDE 共享的记录，本地草稿按项目与 IDE 分开保存。

输入工具还可添加、编辑、删除本机快捷回复，并保存离线任务。断网时底部“存任务”变为“存离线”；联网后在“离线任务”里手动同步到原项目的未派发草稿，不受电脑当前项目切换影响。同一同步编号重试复用原回执，成功后保留本机副本；回填修改、删除副本均由你操作。仅保存文字与已上传文件引用，清除浏览器数据会删除本机记录。

设置内可调整截图刷新频率、闲置暂停时间、输入字号和默认监控展开状态；“仅手动刷新”模式保留截图按钮。设置只影响当前浏览器。“测试服务连接”会重新读取项目和 IDE，不同步或派发离线任务。OpenCode 后续功能已按优先级暂缓。

顶部 IDE 操作面板可启动、聚焦、最大化和确认关闭 IDE；按实际适配能力开放当前项目与历史会话。截图裁剪提供四边距与保留区域预览，窗口移屏或无法确认显示器时阻止保存，重新读取后再调整。关闭 IDE 会结束该 IDE 的运行实例，请先保存电脑端内容。

任务区“多选”可全选当前可见结果，并批量派发、验收待验收任务或确认删除；失败项保留选择，未确认请求会停止后续操作。键盘压缩视口中，多选时收起输入栏，退出恢复原草稿。IDE 面板还可读取电脑锁屏状态、唤醒或关闭显示器；无桌面 IDE 也可进入这些电脑操作。

“OpenCode 会话”通过当前桥接服务查看本机 OpenCode 的当前项目会话与最近 30 条文本消息，并手动创建空会话；认证留在电脑端，新建不发送当前输入。电脑端 OpenCode 服务需先启动，此入口尚未提供完整消息发送 / 工具输出 / 多服务器管理。其余 App 差异与接续范围见 [手机功能对齐计划](docs/MOBILE_APP_PARITY_PLAN.md)。

监控复用安卓端保存在服务器上的 IDE 裁剪边距，截图横向铺满，较长画面可在监控区上下滑动；可切换监控区域高度，协调监控和任务的显示空间。页面两分钟无操作后暂停截图，点击、触摸或键盘操作即可恢复；切到后台或打开弹窗时也暂停截图。自动刷新保留上一张截图和查看位置，暂停时显示最后更新时间。

HTTPS 下会安装离线页面缓存；普通 HTTP 仍可在线使用和添加桌面入口，但不能启用离线缓存。缓存仅包含界面资源，消息、任务和截图始终从服务读取。本轮未接入关闭页面后的后台推送通知。

## 开发入口

| 文档 | 用途 |
|---|---|
| `AGENTS.md` | AI Agent 最小项目规则 |
| `PROGRESS.md` | 当前项目状态、任务、未解决 Bug |
| `TECH_DEBT.md` | 技术债、安全风险、清理项 |
| `.github/copilot-instructions.md` | Copilot / 手机桥接补充规则 |
| `docs/README.md` | 文档索引 |
| `installer/README.md` | Windows 安装包、staging 与运行时说明 |
| `scripts/README.md` | 测试、提交前检查、快捷安装脚本 |
| `docs/release/PUBLIC_RELEASE_PLAN.md` | 公开发布范围与验收门槛 |
| `docs/release/BUILDING.md` | 构建安装包、清单及校验和 |
| `SECURITY.md` / `CONTRIBUTING.md` | 安全报告与参与开发 |

## 当前状态

项目处于持续整理和模块化阶段。新的开发原则是：

- 保持项目简单。
- 优先复用现有模块。
- 文件过长或职责过多时及时拆分，避免单文件承载过多功能。
- 技术债统一记录到 `TECH_DEBT.md`。

## 许可

本项目采用 [Apache License 2.0](LICENSE)。
