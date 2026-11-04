---
tags: [tools, design, mcp]
所属模块: src/sec/tools/mcp/client.py
---

# MCP 客户端

> 对应源码：`src/sec/tools/mcp/client.py`（占位，未实现）。

## 职责（先看这个）

维护与 MCP server 的连接，提供「发现工具 / 调用工具」两类操作。

## 设计要点

| 能力 | 说明 |
| --- | --- |
| 传输 | stdio（子进程）/ SSE / streamable HTTP |
| 发现 | `initialize` → `tools/list` |
| 调用 | `tools/call`，参数与结果走 JSON-RPC |
| 生命周期 | 连接建立、心跳、断开、重连（指数退避） |
| 取消 | 转发 `notifications/cancelled` |

## 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 一个 client 一个连接还是连接池 | 一连接一 server | MCP server 通常有状态 |
| 重连策略 | 复用 [[retry]] 思路（退避 + 上限） | 与 LLM provider 一致 |
| 超时 | 每次调用可配，默认 60s | 工具可能慢 |

## 相关

- [[mcp总览]]（MOC）
- [[bridge]]
