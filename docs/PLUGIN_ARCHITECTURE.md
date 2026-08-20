# AideLink 插件架构

## 边界

AideLink Core 保留通用任务协议、浏览器输入框标定/派发、下载归集能力和桌面 IDE 通信。
特定内容生产流程通过插件提供，例如 AI 视频的 `media_shot`、视频生成平台编排和
MoneyPrinterTurbo 终剪。

## P0 约束

- 插件由 `plugins/*/aidelink-plugin.json` 声明。
- 每个插件必须有显式特性开关；外部插件默认关闭，随安装包提供的内置插件可在清单中声明默认开启。
- 入口文件必须位于插件目录内；单个插件异常不得阻止 Core 启动。
- 插件只能通过 `PluginContext` 和注册表接入，避免直接修改 Core 私有状态。
- P1 已将视频 MCP 实现和新建 `media_shot` 契约迁入插件；Core 暂时保留同名兼容代理。
- P2 已将 Web 注入页的视频操作与分镜卡片改为插件 UI contribution；Core 只保留通用网页目标管理。

## 后续迁移

1. P3：把 MoneyPrinterTurbo、平台时长限制和素材归集策略改为可替换适配器。
2. P4：完成数据迁移、独立打包、卸载回退和公开安装说明。
