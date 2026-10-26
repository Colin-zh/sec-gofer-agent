---
tags: [session, design]
所属模块: src/sec/session/session.py
---

# 会话设计

> 对应源码：`src/sec/session/session.py`

## 职责

表示一次 Agent 运行的生命周期单元，承载元信息、对话历史、配置与结果。

## 核心设计要点

- **会话元信息**：id、创建时间、模型、工具集、状态
- **对话历史**：委托 [[short_term]] 管理
- **状态追踪**：结合 [[state]] 状态机
- **持久化**：可序列化，交由 [[session_store]] 存储与恢复

## 依赖与关系

- 依赖：[[message]]、[[state]]、[[short_term]]
- 被调用：[[runner]]、[[agent]]、[[session_store]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
