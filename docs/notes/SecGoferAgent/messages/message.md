---
tags: [messages, design, core]
所属模块: src/sec/messages/message.py
---

# 消息类型设计

> 对应源码：`src/sec/messages/message.py`

## 职责

定义 system / user / assistant / tool 统一消息结构，作为内部流转的标准载体。

## 核心设计要点

- **标准角色**：`system` / `user` / `assistant` / `tool`
- **工具消息**：携带 tool_call_id 与工具结果，关联 [[tool]] 调用
- **厂商适配**：提供 to/from 各厂商格式的转换，供 [[openai_provider]]、[[anthropic_provider]] 使用
- **不可变 + 可哈希**：便于缓存与去重

## 依赖与关系

- 被依赖：[[base]]、[[context]]、[[loop]]、[[models]] 均依赖本类型

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
