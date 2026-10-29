---
tags: [utils, design]
所属模块: src/sec/utils/__init__.py
---

# 内部工具函数设计

> 对应源码：`src/sec/utils/__init__.py`

## 职责

提供跨模块复用的通用函数，不对外承诺 API 稳定性。

## 核心设计要点

- **序列化**：消息/结果的 JSON 序列化辅助
- **ID 生成**：session_id / trace_id / span_id 等唯一 ID
- **异步辅助**：并发限流、超时包装、优雅取消
- **边界**：仅内部使用，不纳入公开 API（避免被下游依赖锁定）

## 依赖与关系

- 被依赖：[[session]]、[[tracing]]、[[logging]] 等

## 相关

- [[Sec-Gofer-Agent架构]]
- [[Sec-Gofer-Agent架构]]
