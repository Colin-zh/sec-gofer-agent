---
tags: [llm, design, provider]
所属模块: src/sec/llm/anthropic_provider.py
---

# Anthropic 适配器设计

> 对应源码：`src/sec/llm/anthropic_provider.py`

## 职责

将 Anthropic Claude API 适配为 [[base]] 统一接口。

## 核心设计要点

- 实现 [[base]] 的 chat / stream / structured 协议
- 请求构造：将内部 [[message]] 转换为 Anthropic 消息格式
- 工具调用：将 [[tool]] schema 映射为 Anthropic tool_use 块
- 流式事件：处理 content_block / tool_use 增量事件
- 长上下文：利用 Claude 长上下文特性，配合 [[context]] 管理

## 依赖与关系

- 实现：[[base]]
- 被调用：[[router]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
