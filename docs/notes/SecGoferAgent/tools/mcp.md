---
tags: [tools, design, mcp]
所属模块: src/sec/tools/mcp/__init__.py
---

# MCP 适配器设计

> 对应源码：`src/sec/tools/mcp/__init__.py`（可选依赖，`mcp` extra）

## 职责

接入 Model Context Protocol，将外部 MCP 工具服务适配为本地 [[tool]]。

## 核心设计要点

- **客户端**：连接 MCP server（stdio / HTTP / SSE）
- **工具映射**：MCP tool → 本地 [[tool]]，自动生成 schema
- **生命周期**：连接建立、心跳、断开与重连
- **可选依赖**：仅在安装 `mcp` extra 时可用，避免强耦合

## 依赖与关系

- 依赖：[[tool]]、外部 mcp 包
- 被调用：[[registry]]（装配）

## 相关

- [[通用Agent SDK架构]]
- [[项目目录结构]]
