---
tags: [messages, design, context]
所属模块: src/sec/messages/context.py
---

# 上下文窗口管理设计

> 对应源码：`src/sec/messages/context.py`

## 职责

负责 token 估算、上下文窗口裁剪、历史压缩与摘要。

## 核心设计要点

- **token 估算**：无精确 tokenizer 时的启发式估算，或按模型 tokenizer 精确计算
- **窗口裁剪**：超限时按策略裁剪（保留 system + 最近消息 + 关键工具结果）
- **压缩/摘要**：对过早历史做摘要，减少信息损失
- **预算控制**：结合 [[settings]] 的 token 预算与 [[metrics]] 统计

## 依赖与关系

- 依赖：[[message]]
- 被调用：[[loop]]、[[short_term]]、[[anthropic_provider]]（长上下文场景）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
