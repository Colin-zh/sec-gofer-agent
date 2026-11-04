---
tags: [tools, design, mcp]
所属模块: src/sec/tools/mcp/bridge.py
---

# MCP 桥接

> 对应源码：`src/sec/tools/mcp/bridge.py`（占位，未实现）。

## 职责（先看这个）

把 MCP 工具描述转换成 `sec.tools.Tool`，使 [[loop]] 无需感知 MCP 协议。

## 映射规则

| MCP | sec.tools |
| --- | --- |
| `name` | `ToolSpec.name`（必要时加前缀避免冲突） |
| `description` | `ToolSpec.description` |
| `inputSchema` | `ToolSpec.parameters`（JSON Schema 直接复用） |
| `annotations.readOnlyHint` | `ToolAnnotations.read_only` |
| `annotations.destructiveHint` | `ToolAnnotations.destructive` |
| 调用 | `executor` 转发到 [[client]] |

## 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 是否包装成 `Tool.from_callable` | ❌ | MCP 已有 schema，不需要从函数签名推断 |
| 命名冲突 | 加 server 前缀（`server__tool`） | 多个 MCP server 可能重名 |
| 注解透传 | ✅ | 让 [[护栏总览]] 的审批能识别只读工具 |

## 相关

- [[mcp总览]]（MOC）
- [[client]]
- [[tool]]（Tool / ToolAnnotations）
