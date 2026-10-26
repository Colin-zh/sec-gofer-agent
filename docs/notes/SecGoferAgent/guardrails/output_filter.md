---
tags: [guardrails, design, safety]
所属模块: src/sec/guardrails/output_filter.py
---

# 输出过滤设计

> 对应源码：`src/sec/guardrails/output_filter.py`

## 职责

在模型/工具返回结果后检查，拦截不合规输出。

## 核心设计要点

- **内容安全**：检测违规、有害内容
- **数据脱敏**：对敏感信息（密钥、PII）做遮蔽
- **格式校验**：结构化输出与 schema 一致性校验
- **结果**：放行 / 拦截 / 脱敏后放行

## 依赖与关系

- 依赖：[[policy]]、[[errors]]
- 被调用：[[loop]]（推理后）、[[runner]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
