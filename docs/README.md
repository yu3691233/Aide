# AideLink 文档中心

> 文档较多，部分内容可能是历史方案。当前状态以根目录 `README.md`、`PROGRESS.md`、`TECH_DEBT.md` 为准。
>
> 最近整理：2026-07-24（核对目录结构，移除不存在的引用）

## 常用入口

| 文档 | 用途 |
|---|---|
| [`../README.md`](../README.md) | 项目入口和快速开始 |
| [`../AGENTS.md`](../AGENTS.md) | AI Agent 最小项目规则 |
| [`../PROGRESS.md`](../PROGRESS.md) | 当前状态、任务、未解决 Bug |
| [`../TECH_DEBT.md`](../TECH_DEBT.md) | 技术债、安全风险、清理项 |
| [`product-principles.md`](product-principles.md) | AideLink 的产品边界、任务流原则和差异化定位 |
| [`architecture/overview.md`](architecture/overview.md) | 系统定位、核心价值和技术选型 |
| [`architecture/decisions.md`](architecture/decisions.md) | 架构设计决策记录（ADR） |

## 目录说明

| 目录 | 内容 |
|---|---|
| `architecture/` | 架构概述、组件、数据流、设计决策 |
| `maintenance/` | 审计、硬编码清理、模块化计划等维护文档 |

## 根目录文档

| 文档 | 用途 |
|---|---|
| [`AIDE_LINK_HANDOFF_V0.1.md`](../AIDE_LINK_HANDOFF_V0.1.md) | v0.1 交接记录（历史） |
| [`AIDE_LINK_V0.1_STATUS.md`](../AIDE_LINK_V0.1_STATUS.md) | v0.1 状态快照（历史） |
| [`AIDELINK_DESKTOP_CAPTURE_FLOATING_WINDOW_TASKS.md`](../AIDELINK_DESKTOP_CAPTURE_FLOATING_WINDOW_TASKS.md) | 浮窗任务拆解（历史） |
| [`AIDELINK_DESKTOP_FLOATING_WINDOW_V1_SERVER_ANALYSIS_TASK.md`](../AIDELINK_DESKTOP_FLOATING_WINDOW_V1_SERVER_ANALYSIS_TASK.md) | V1 服务端分析任务（历史） |
| [`AIDELINK_DESKTOP_FLOATING_WINDOW_V1_SERVER_ANALYSIS.md`](../AIDELINK_DESKTOP_FLOATING_WINDOW_V1_SERVER_ANALYSIS.md) | V1 服务端分析（历史） |
| [`product-principles.md`](../product-principles.md) | 产品原则 |
| [`version_features.md`](../version_features.md) | 版本特性记录 |
| [`workflow.md`](../workflow.md) | 多 IDE 协同工作流 |
| [`git-workflow.md`](../git-workflow.md) | Git 工作流 |

## 维护原则

- 新的当前状态不要写进 `docs/` 的历史文档，优先更新 `PROGRESS.md`。
- 技术债统一写入 `TECH_DEBT.md`。
- 长方案和历史记录可以放入 `docs/`，但要标明日期和时效。
