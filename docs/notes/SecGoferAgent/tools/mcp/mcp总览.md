---
tags: [tools, design, mcp, moc]
所属模块: src/sec/tools/mcp/
---

# MCP 适配器（MOC）

> tools/mcp 包的导航入口。**当前为骨架，未实现。**

## 职责

把外部 Model Context Protocol 服务适配为本地 [[tool]]，复用社区/第三方工具生态。

| 组件 | 文档 | 职责 |
| --- | --- | --- |
| 客户端 | [[client]] | stdio / SSE / HTTP 连接、心跳、重连 |
| 桥接 | [[bridge]] | MCP tool → `sec.tools.Tool` |

## 核心流程

```
MCP server（stdio / HTTP / SSE）
  → client 建立连接并发现工具
  → bridge 映射为 Tool（JSON Schema 作为 parameters）
  → 注册进 [[registry]]
  → 供 [[loop]] 调用
```

## 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 放 `tools/mcp/` 还是顶层 `mcp/` | `tools/mcp/` | MCP 本质是「工具来源」，放工具包内聚 |
| 是否强依赖 | 可选 extra（`mcp`） | 避免把 MCP 依赖强加给不用它的用户 |
| resources / prompts 支持 | ⏸ 后置 | 先做 tools（最常见），其余按需 |

## 何时做

**P4 之后**（内置工具稳定、有真实 MCP 服务要接时）。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **MCP 规范** | tools/resources/prompts 三类能力，JSON-RPC over stdio/SSE |
| **OpenAI Agents SDK** | `agents/mcp/` 独立子包 + 生命周期管理 |
| **pi** | MCP 工具统一映射进 ToolRegistry |

## 相关

- [[tool]]
- [[registry]]
- [[工具总览]]
