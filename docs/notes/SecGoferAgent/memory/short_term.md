---
tags: [memory, design]
所属模块: src/sec/memory/short_term.py
---

# 短期记忆设计

> 对应源码：`src/sec/memory/short_term.py`

## 职责

管理当前会话的对话历史，负责消息追加、截断与窗口内检索。

## 核心设计要点

- **追加**：有序追加 [[message]]，维护时间序
- **截断**：配合 [[context]] 做窗口裁剪
- **检索**：按角色/时间/工具调用关联查询近期消息
- **不持久**：短期记忆生命周期与 [[session]] 绑定，落盘交给 [[session_store]]

## 依赖与关系

- 依赖：[[message]]、[[context]]
- 被调用：[[session]]、[[loop]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
