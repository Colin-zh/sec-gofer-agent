---
tags: [llm, design, core]
所属模块: src/sec/llm/base.py
---

# 模型统一接口设计

> 对应源码：`src/sec/llm/base.py`

## 职责

定义 LLM 提供者的抽象协议，是所有模型适配器的公共契约。

## 核心设计要点

- **统一方法**：`chat`（补全）、`stream`（流式）、`structured`（结构化输出）
- **返回类型**：统一的消息/用量结构，屏蔽厂商差异
- **结构化输出**：基于 JSON Schema 约束，配合 [[tool]] 的函数调用
- **用量统计**：返回 token 用量，供 [[metrics]] 统计成本

## 依赖与关系

- 依赖：[[message]]（消息类型）
- 被依赖：[[openai_provider]]、[[anthropic_provider]] 实现本接口
- 被调用：[[loop]]、[[router]]、[[planner]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
