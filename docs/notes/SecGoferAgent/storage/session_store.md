---
tags: [storage, design]
所属模块: src/sec/storage/session_store.py
---

# 会话存储设计

> 对应源码：`src/sec/storage/session_store.py`

## 职责

提供会话及其消息的持久化读写，支撑会话恢复与审计。

## 核心设计要点

- **CRUD**：创建、读取、更新、删除 [[session]] 与 [[message]]
- **恢复**：按 id 完整还原会话（元信息 + 历史 + 状态）
- **审计**：保留历史消息用于回溯与合规
- **异步**：全程 `async`，与 SDK 异步模型一致

## 依赖与关系

- 依赖：[[engine]]、[[models]]、[[session]]
- 被调用：[[runner]]、[[session]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
