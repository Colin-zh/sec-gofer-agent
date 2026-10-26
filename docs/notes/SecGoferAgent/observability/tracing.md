---
tags: [observability, design, tracing]
所属模块: src/sec/observability/tracing.py
---

# 调用链追踪设计

> 对应源码：`src/sec/observability/tracing.py`

## 职责

记录一次运行的 trace/span 结构，支持导出与可视化分析。

## 核心设计要点

- **trace**：一次运行一个 trace，关联 [[session]]
- **span**：每步推理、每次工具调用、每次模型请求为一个 span
- **字段**：起止时间、输入输出摘要、token 用量、错误
- **导出**：支持结构化导出（如 OpenTelemetry 兼容格式）

## 依赖与关系

- 依赖：[[session]]、[[logging]]
- 被调用：[[loop]]、[[runner]]、[[agent]]

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
