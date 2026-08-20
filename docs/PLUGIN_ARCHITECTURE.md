# AideLink 插件架构

## 边界

AideLink Core 保留通用任务协议、浏览器输入框标定/派发、下载归集能力和桌面 IDE 通信。
特定内容生产流程通过插件提供，例如 AI 视频的 `media_shot`、视频生成平台编排和
MoneyPrinterTurbo 终剪。

## P0 约束

- 插件由 `plugins/*/aidelink-plugin.json` 声明。
- 每个插件必须由显式特性开关启用，默认关闭。
- 入口文件必须位于插件目录内；单个插件异常不得阻止 Core 启动。
- 插件只能通过 `PluginContext` 和注册表接入，避免直接修改 Core 私有状态。
- 当前视频功能仍由 Core 执行，P0 不改变用户行为。

## 后续迁移

1. P1：将 `media_shot` 任务契约和视频 MCP 工具移入插件，并保留兼容代理。
2. P2：将 Web 注入页中的视频工作区改为 UI 注册项。
3. P3：把 MoneyPrinterTurbo、平台时长限制和素材归集策略改为可替换适配器。
4. P4：完成数据迁移、独立打包、卸载回退和公开安装说明。
