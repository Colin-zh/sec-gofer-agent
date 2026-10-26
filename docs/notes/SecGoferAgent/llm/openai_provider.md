---
tags: [llm, design, provider]
所属模块: src/sec/llm/openai_provider.py
---

# OpenAI 适配器设计

> 对应源码：`src/sec/llm/openai_provider.py`

## 职责

将 OpenAI（及兼容协议，如本地 vLLM/Ollama）API 适配为 [[base]] 统一接口。

## 核心设计要点

- 实现 [[base]] 的 chat / stream / structured 协议
- 请求构造：将内部 [[message]] 转换为 OpenAI 消息格式
- 函数调用：将 [[tool]] 的 JSON Schema 映射为 OpenAI tools 参数
- 流式事件转换：将 SSE 事件统一为内部流式事件
- 兼容本地模型：通过 base_url 支持 OpenAI 兼容服务

## 依赖与关系

- 实现：[[base]]
- 被调用：[[router]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
