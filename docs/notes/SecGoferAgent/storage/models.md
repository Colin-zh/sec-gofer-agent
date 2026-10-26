---
tags: [storage, design, orm]
所属模块: src/sec/storage/models.py
---

# ORM 模型设计

> 对应源码：`src/sec/storage/models.py`

## 职责

定义会话、消息、检查点等核心表的 SQLAlchemy ORM 映射。

## 核心设计要点

- **表设计**：`sessions`、`messages`、`checkpoints` 等核心表
- **字段**：id、时间戳、状态、JSON 序列化字段（对话历史/检查点快照）
- **索引**：会话 id、状态、创建时间等常用查询建索引
- **版本化**：预留 schema 迁移（Alembic）的演进空间

## 依赖与关系

- 依赖：[[engine]]、[[message]]（映射目标）
- 被依赖：[[session_store]]、[[checkpoint_store]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
