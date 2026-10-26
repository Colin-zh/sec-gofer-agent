---
tags: [orchestration, design, workflow]
所属模块: src/sec/orchestration/workflow.py
---

# 工作流编排设计

> 对应源码：`src/sec/orchestration/workflow.py`

## 职责

用 DAG/状态机定义多步骤流程，支持条件分支、循环与串并行组合。

## 核心设计要点

- **DAG 定义**：节点为 Agent/工具/子流程，边定义依赖
- **条件分支**：按上一步结果路由到不同分支
- **循环**：支持带退出条件的循环
- **串并行调度**：无依赖节点并行，有依赖串行
- **状态追踪**：整体进度交由 [[state]] 与 [[tracing]] 记录

## 依赖与关系

- 依赖：[[subagent]]、[[agent]]、[[state]]
- 被调用：SDK 顶层编排入口

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
