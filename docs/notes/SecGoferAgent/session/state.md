---
tags: [session, design, state]
所属模块: src/sec/session/state.py
---

# 状态机设计

> 对应源码：`src/sec/session/state.py`

## 职责

定义会话/任务的执行状态及合法迁移，支撑断点续跑与并发控制。

## 核心设计要点

- **状态集**：`idle / running / waiting_input / done / failed / cancelled`
- **迁移表**：显式声明合法迁移，拒绝非法跳转
- **等待输入**：`waiting_input` 支撑 [[policy]] 的 HITL 审批挂起
- **恢复语义**：配合 [[checkpoint_store]] 从中间状态恢复

## 依赖与关系

- 被依赖：[[session]]、[[checkpoint_store]]
- 关联：[[policy]]（审批挂起）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
