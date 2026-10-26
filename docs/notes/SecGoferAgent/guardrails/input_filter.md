---
tags: [guardrails, design, safety]
所属模块: src/sec/guardrails/input_filter.py
---

# 输入过滤设计

> 对应源码：`src/sec/guardrails/input_filter.py`

## 职责

在请求进入模型前做安全检查，阻断或清洗不合规输入。

## 核心设计要点

- **敏感词/内容**：检测并阻断违规内容
- **注入防护**：识别 prompt injection 尝试
- **超长/异常输入**：长度、编码、格式校验
- **策略来源**：规则可配置，结合 [[policy]]
- **结果**：放行 / 阻断（抛 [[errors]]）/ 清洗后放行

## 依赖与关系

- 依赖：[[policy]]、[[errors]]
- 被调用：[[loop]]（推理前）、[[runner]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
