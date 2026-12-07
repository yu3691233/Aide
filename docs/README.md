# AideLink 文档中心

> 文档较多，部分内容可能是历史方案。当前状态以根目录 `README.md`、`PROGRESS.md`、`TECH_DEBT.md` 为准。
>
> 最近整理：2026-10-05（修正文档位置与失效链接，同步当前开发入口）

## 常用入口

| 文档 | 用途 |
|---|---|
| [`../README.md`](../README.md) | 项目入口和快速开始 |
| [`../AGENTS.md`](../AGENTS.md) | AI Agent 最小项目规则 |
| [`../PROGRESS.md`](../PROGRESS.md) | 当前状态、任务、未解决 Bug |
| [`../TECH_DEBT.md`](../TECH_DEBT.md) | 技术债、安全风险、清理项 |
| [`product-principles.md`](product-principles.md) | AideLink 的产品边界、任务流原则和差异化定位 |

## 目录说明

| 目录 | 内容 |
|---|---|
| `architecture/` | 历史架构与设计参考；涉及已删除功能时以当前代码和进度为准 |
| `maintenance/` | 审计、硬编码清理、模块化计划等维护文档 |
| `release/` | 公开发布工作清单、隐私与签名申请草稿 |

## docs/ 目录文件

| 文档 | 用途 |
|---|---|
| [`product-principles.md`](product-principles.md) | AideLink 的产品边界、任务流原则和差异化定位 |
| [`version_features.md`](version_features.md) | 版本特性记录 |
| [`workflow.md`](workflow.md) | 多 IDE 协同工作流 |
| [`git-workflow.md`](git-workflow.md) | Git 工作流 |
| [`PLUGIN_ARCHITECTURE.md`](PLUGIN_ARCHITECTURE.md) | 浏览器扩展 / MCP / 插件协议 |
| [`AIDE_LINK_V0.1_STATUS.md`](AIDE_LINK_V0.1_STATUS.md) | v0.1 状态快照（历史） |
| [`AIDELINK_DESKTOP_CAPTURE_FLOATING_WINDOW_TASKS.md`](AIDELINK_DESKTOP_CAPTURE_FLOATING_WINDOW_TASKS.md) | 浮窗任务拆解（历史） |
| [`architecture/overview.md`](architecture/overview.md) | 历史系统定位与技术选型参考 |
| [`architecture/components.md`](architecture/components.md) | 历史组件说明，文件头已标记过时 |
| [`architecture/data-flow.md`](architecture/data-flow.md) | 历史数据流参考 |
| [`architecture/decisions.md`](architecture/decisions.md) | 架构设计决策记录（ADR） |
| [`maintenance/hardcoding-and-modularization-plan-2026-07-04.md`](maintenance/hardcoding-and-modularization-plan-2026-07-04.md) | 硬编码清理与模块化计划（2026-07-04 历史快照） |
| [`release/PRIVACY_DRAFT.md`](release/PRIVACY_DRAFT.md) | 隐私声明草稿 |
| [`release/PUBLIC_RELEASE_WORKLIST.md`](release/PUBLIC_RELEASE_WORKLIST.md) | 公开发布工作清单 |
| [`release/PUBLIC_RELEASE_PLAN.md`](release/PUBLIC_RELEASE_PLAN.md) | 当前发布准备范围、验证结果及剩余门槛 |
| [`release/BUILDING.md`](release/BUILDING.md) | Windows 构建、清单、校验和与 CI |
| [`release/OFFLINE_COMPONENTS.md`](release/OFFLINE_COMPONENTS.md) | 离线安装和可选依赖的网络边界 |
| [`release/SIGNPATH_APPLICATION_DRAFT.md`](release/SIGNPATH_APPLICATION_DRAFT.md) | SignPath 申请草稿 |

## 维护原则

- 新的当前状态不要写进 `docs/` 的历史文档，优先更新 `PROGRESS.md`。
- 技术债统一写入 `TECH_DEBT.md`。
- 长方案和历史记录可以放入 `docs/`，但要标明日期和时效。
