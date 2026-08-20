# AI 视频制作工作流插件

这是视频工作流从 AideLink Core 拆出的 P0 插件外壳，当前默认关闭，尚未接管现有功能。

启用方式仅用于开发验证：设置环境变量
`AIDELINK_FEATURE_VIDEO_WORKFLOW_PLUGIN=1` 后启动服务。P1 会迁移 `media_shot`
任务语义和 MCP 视频工具；P2 再迁移悬浮窗视频工作区与 MoneyPrinterTurbo 适配器。

插件关闭或加载失败时，AideLink Core 保持当前行为不变。
