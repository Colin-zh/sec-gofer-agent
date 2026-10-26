---
tags: [orchestration, design, handoff]
所属模块: src/sec/orchestration/handoff.py
---

# Agent 交接设计

> 对应源码：`src/sec/orchestration/handoff.py`

## 职责

实现多个 [[agent]] 之间的任务交接与上下文传递，支持路由式协作。

## 核心设计要点

- **交接协议**：源 Agent 产出交接包（任务 + 上下文摘要 + 目标 Agent）
- **上下文传递**：关键信息浓缩传递，避免全量历史
- **路由**：按能力/规则选择目标 Agent
- **可回溯**：交接链记录，供 [[tracing]] 追踪完整协作路径

## 依赖与关系

- 依赖：[[agent]]、[[subagent]]、[[message]]
- 关联：[[workflow]]（作为其边的一种实现）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
