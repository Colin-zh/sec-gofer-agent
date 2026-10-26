---
tags: [storage, design, checkpoint]
所属模块: src/sec/storage/checkpoint_store.py
---

# 检查点存储设计

> 对应源码：`src/sec/storage/checkpoint_store.py`

## 职责

保存任务执行状态快照，支持失败后从中间状态恢复。

## 核心设计要点

- **快照内容**：[[state]] 状态、已执行步骤、[[working]] 工作记忆、消息历史
- **写入时机**：每步执行后 / 关键节点 / 定时
- **恢复**：加载快照，从 [[state]] 允许的中间态继续
- **清理**：完成或过期后清理快照，控制存储膨胀

## 依赖与关系

- 依赖：[[engine]]、[[models]]、[[state]]
- 被调用：[[loop]]、[[runner]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
