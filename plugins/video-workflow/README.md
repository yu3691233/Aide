# AI 视频制作工作流插件

这是视频工作流从 AideLink Core 拆出的插件。P1 已接管 `media_shot` 创建契约以及
`push_media_shot_tasks`、`harvest_media_download`、`assemble_video_via_mpt`
三个 MCP 工具实现。

P2 已通过浮窗 UI 注册表接管自动绑定、一键派发、目标任务绑定和完整分镜卡片区。
Core 继续提供通用的浏览器目标标定、聚焦、额度状态和监听能力。

启用方式仅用于开发验证：设置环境变量
`AIDELINK_FEATURE_VIDEO_WORKFLOW_PLUGIN=1` 后启动服务。迁移期间，Core 中保留轻量
MCP 兼容代理，因此旧版技能调用不需要修改。P2 将迁移悬浮窗视频工作区与
MoneyPrinterTurbo 适配器。

插件关闭或加载失败时，AideLink Core 保持当前行为不变。
