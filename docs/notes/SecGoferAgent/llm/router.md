---
tags: [llm, design, router]
所属模块: src/sec/llm/router.py
---

# 模型路由器设计

> 对应源码：`src/sec/llm/router.py`

## 职责

按规则将请求路由到具体提供者，支持多模型切换与失败降级。

## 核心设计要点

- **路由规则**：模型名 → 提供者映射，可配置
- **能力路由**：按任务类型（长文本/结构化/工具调用）选择模型
- **fallback**：请求失败时按优先级切换到备用模型
- **成本/限流感知**：结合 [[metrics]] 的成本与速率限制做选择

## 依赖与关系

- 依赖：[[base]]、[[openai_provider]]、[[anthropic_provider]]
- 被调用：[[loop]]、[[agent]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
