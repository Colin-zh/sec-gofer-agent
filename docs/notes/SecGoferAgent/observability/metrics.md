---
tags: [observability, design, metrics]
所属模块: src/sec/observability/metrics.py
---

# 指标统计设计

> 对应源码：`src/sec/observability/metrics.py`

## 职责

收集 token 用量、成本、延迟、成功率等运行指标。

## 核心设计要点

- **token 用量**：从 [[base]] 返回的用量汇总
- **成本**：按模型单价折算，支持 [[settings]] 配置单价
- **延迟**：各阶段耗时分布
- **成功率**：任务/工具/模型调用成功率
- **聚合**：按会话、按模型、按时间维度聚合

## 依赖与关系

- 依赖：[[base]]（用量）、[[settings]]（单价）
- 被调用：[[runner]]、[[loop]]、[[router]]（成本路由）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
