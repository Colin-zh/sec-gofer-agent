---
tags: [observability, design, logging]
所属模块: src/sec/observability/logging.py
---

# 结构化日志设计

> 对应源码：`src/sec/observability/logging.py`

## 职责

统一的日志格式、级别与上下文注入，贯穿各模块。

## 核心设计要点

- **结构化**：JSON 或键值日志，便于采集分析
- **上下文注入**：自动附带 session_id / trace_id / span_id
- **级别**：DEBUG（调试）/ INFO（运行）/ WARNING（降级）/ ERROR（失败）
- **脱敏**：日志中遮蔽敏感字段，联动 [[output_filter]] 的脱敏规则

## 依赖与关系

- 依赖：[[session]]（上下文 id）
- 被依赖：所有模块（横切关注点）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
