---
tags: [tools, design, mcp]
所属模块: src/sec/tools/mcp/bridge.py
status: implemented
---

# MCP 桥接（bridge）

> 对应源码：`src/sec/tools/mcp/bridge.py`
> 上游：[[tools/mcp/client]]（`McpClient.list_tools()` 调它）

## 职责

只做两件事：

1. **映射**：MCP 的 `Tool`（`name` / `description` / `inputSchema` / `annotations`）
   → `ToolSpec` / `ToolAnnotations`
2. **转发**：`_McpExecutor` 把 `Tool.run()` 交给 `McpClient.call()`

**不做**：连接管理、重试、目录版本——那是 [[tools/mcp/client]] 的事。
所以依赖方向是 `client → bridge`（bridge 不 import client）。

## 映射表

| MCP | sec.tools | 说明 |
| --- | --- | --- |
| `name` | `ToolSpec.name` | 加 `<server>__` 前缀（可关） |
| `description` | `ToolSpec.description` | 缺失时给 `MCP tool from <server>` |
| `inputSchema` | `ToolSpec.parameters` | **直接复用**（已经是 JSON Schema） |
| `annotations.readOnlyHint` | `ToolAnnotations.read_only` | 缺失 → `False`（保守） |
| `annotations.destructiveHint` | `destructive` | 缺失 → `True` |
| `annotations.idempotentHint` | `idempotent` | 缺失 → `False` |
| `annotations.openWorldHint` | `open_world` | 缺失 → `True` |
| 调用 | `_McpExecutor` → `server.call()` | 文本 + `is_error` |

## 关键决策

### 决策 1：不用 `Tool.from_callable`

`from_callable` 从 Python 函数签名**推断** schema。MCP 已经给了 `inputSchema`，
反推函数签名是多余的一步（而且复杂类型推不出来）。

所以 `_McpExecutor` 直接实现 `ToolExecutor` 协议。

**顺带删掉了 `Tool.from_mcp()` / `Tool.from_subagent()`**（两个 `raise NotImplementedError`
的类方法 = API 谎言；后者已被 [[orchestration/subagent]] 的 `as_tool()` 取代）。

### 决策 2：双下划线前缀

```
"filesystem" + "read_file"  →  "filesystem__read_file"
```

**为什么不是单下划线**：`fs_read_file` 里哪段是 server 名？（`fs` / `fs_read`？）
MCP server 名和工具名都可能含下划线，单下划线会不可逆地混在一起。

`list_tools(prefix="")` 可以关掉（单 server 场景工具名更干净）。

### 决策 3：注解保守缺省

`readOnlyHint` 缺失时给 `read_only=False`（不假设只读）。

**hint 不是授权边界**：它只是给模型/护栏的提示。真正的约束在
[[guardrails/护栏总览]]（写操作审批）和 host 的白名单（哪些 server 允许连）。

MCP 规范也说 hint 不保证准确——server 可以撒谎。

## 结果归一化

`CallToolResult.content` 是 `list[TextContent | ImageContent | ResourceContent]`，
`ToolResultContent.content` 是**纯文本**。所以：

| MCP block | 转成 |
| --- | --- |
| `TextContent` | 原文 |
| `ImageContent` | `[image: <mime>]` |
| `ResourceContent` | `[resource: <uri>]` |
| 其他 | `[<type> content]` |

没有文本但有 `structuredContent` → 用它的 `str()`。

**二进制内容不内联**：要原图得按 URI 自己取（`ToolResultContent` 不适合放 base64）。

## resolver 的两种写法

`McpClient.resolver()` 给 `DefaultToolResolver(mcp=...)` 用（同步回调）：

```python
async with McpClient.stdio(...) as client:
    resolver = DefaultToolResolver(mcp=client.resolver())
    resolver.resolve(ResourceRef("mcp", "fake:echo"))   # 带 server 名
    resolver.resolve(ResourceRef("mcp", "echo"))        # 只写工具名
```

| 输入 | 行为 |
| --- | --- |
| `"fake:echo"` | 校验 server 名匹配 → 解析 |
| `"echo"` | 直接用 |
| `"other:echo"` | `McpError`（连接是 fake，不是 other） |
| `"missing"` | `McpError`（带 `available: [...]` 清单） |

**注意 `call()` 与 `resolver()` 的差异**：

- `resolver()` 在**发送前**拒绝未知工具（带可用清单，调用方立刻知道错了）
- `call()` 直传远端，未知工具由 server 返回 `isError=True`

## 未实现

| 能力 | 状态 |
| --- | --- |
| 输出 schema 校验（`outputSchema`） | ❌ 直接把结果当文本 |
| 二进制/多模态内容透传 | ❌ 只给占位符 |
| 工具级超时（现在只有 server 级默认） | ❌ `tool_from_mcp(timeout=)` 参数暂未生效 |

## 对应实现

> `src/sec/tools/mcp/bridge.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 27 | `class McpCallResult` | 一次 MCP 工具调用的结果（已归一化成文本）。 |
| 75 | `def tool_from_mcp` | 把一个 MCP 工具描述映射成 `sec.tools.Tool`。 |

## 相关

- [[tools/mcp/client]]（`McpClient`）
- [[tools/mcp/mcp总览]]
- [[tools/tool]]（`Tool` / `ToolSpec` / `ToolAnnotations` / `ToolExecutor`）
- [[orchestration/subagent]]（`as_tool` 取代了 `Tool.from_subagent`）
