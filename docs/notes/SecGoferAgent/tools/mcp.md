---
tags: [tools, design, mcp]
所属模块: src/sec/tools/mcp/__init__.py
---

# MCP 适配器设计

> 对应源码：`src/sec/tools/mcp/__init__.py`（可选依赖，`mcp` extra）

## 职责

接入 Model Context Protocol，将外部 MCP 工具服务适配为本地 [[tool]]，复用社区/第三方工具生态。

## 核心流程

```
MCP server（stdio / HTTP / SSE）→ 发现工具 → 映射为 Tool（from_mcp）
→ 注册进 [[registry]] → 供 loop 调用
```

## 关键设计

- **映射**：MCP tool → `Tool.from_mcp`（JSON Schema 作为 parameters，`McpExecutor` 内部发请求）
- **生命周期**：连接建立、心跳、断开、重连
- **可选依赖**：仅在安装 `mcp` extra 时可用，避免强耦合

## P 阶段

- **P4 实现**（工具生态成熟后接入）

## 相关

- [[tool]]
- [[registry]]
- [[通用Agent SDK架构]]
- [[项目目录结构]]
