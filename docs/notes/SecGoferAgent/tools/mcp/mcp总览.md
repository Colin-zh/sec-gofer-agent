---
tags: [tools, design, mcp, moc]
所属模块: src/sec/tools/mcp/
status: implemented
---

# MCP 适配器（MOC）

> 把外部 Model Context Protocol 服务映射成本地 [[tools/tool]]，复用社区工具生态。

## 组件

| 组件 | 文档 | 职责 | 状态 |
| --- | --- | --- | --- |
| 客户端 | [[tools/mcp/client]] | 连接生命周期 + `list_tools` / `call` | ✅ P0（stdio） |
| 桥接 | [[tools/mcp/bridge]] | MCP Tool → `sec.tools.Tool` | ✅ |

```python
from sec.tools.mcp import McpClient

async with McpClient.stdio(
    command="npx", args=["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]
) as client:
    tools = await client.list_tools()        # (filesystem__read_file, ...)
    agent = Agent(name="a", tools=tools)
    result = await agent.run(task, settings=settings)
```

## 核心流程

```
MCP server（子进程）
  → stdio_client 建立连接 → ClientSession.initialize()
  → tools/list 拿目录
  → bridge 映射成 Tool（inputSchema 直接当 parameters）
  → 注册进 ToolRegistry
  → loop 调用时 _McpExecutor 转发 tools/call
```

## 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 放 `tools/mcp/` 还是顶层 `mcp/` | `tools/mcp/` | MCP 本质是「工具来源」 |
| 是否强依赖 | 可选 extra（`mcp`）+ `__init__` 懒加载 | 不用 MCP 的人不装；`import sec` 不受影响 |
| 连接生命周期 | **`async with`**（显式） | 懒连接有隐藏状态；单例池跨 loop 会炸（见 [[tools/mcp/client]]） |
| 工具名 | `<server>__<tool>` | 双下划线分得清边界（`fs_read_file` 是哪段？） |
| 注解缺失 | 保守（`read_only=False`） | hint 是提示不是授权 |

## 已实现

| 能力 | 说明 |
| --- | --- |
| **三种传输** | `stdio`（子进程）/ `sse` / `streamable-http`（远程） |
| `initialize` / `tools/list` / `tools/call` | — |
| 超时（只限本地等待） | 超时抛 `OutcomeUnknownError`，**不自动重试** |
| 注解映射（4 个 hint） | 缺失时保守（`read_only=False`） |
| **目录 revision 漂移检测** | 旧 `Tool` 调新目录 → `CatalogDriftError` |
| **惰性重连**（退避 + 重新 initialize） | 连接断后**下一次**调用自动修好；失败的那次不重试 |
| `resolver()` 接 `DefaultToolResolver(mcp=)` | 支持 `"server:tool"` / `"tool"` |

## 三类失败（务必区分）

| 错误 | 含义 | 能重试吗 |
| --- | --- | --- |
| `McpError` | 未连接 / server 明确返回错误 | ✅ |
| `CatalogDriftError` | 工具目录变了，旧 `Tool` 的参数 schema 可能不匹配 | 重新 `list_tools()` |
| **`OutcomeUnknownError`** | 请求**可能已在远端执行**，但没拿到结果（超时 / 断连） | ❌ **不能盲目重放** |

MCP 通用调用没有幂等保证——重放一个退款可能退两次。

## 未实现（已决定不做）

| 能力 | 为什么不做 |
| --- | --- |
| `resources/list` / `resources/read` | 资源是「可读 URI」，工具是「有副作用的动作」，语义不同；需要时用 `http` namespace 自己接 |
| `prompts/list` / `prompts/get` | 和 [[cognition/procedural/skills/技能总览]] 语义重叠（都是「方法模板」），再加一层会分裂 |
| OAuth / token 刷新 | 由调用方通过 `http_client=httpx.AsyncClient(headers=...)` 提供 |
| 目录轮询热更新 | 需要时显式 `await server.reconnect()`（未暴露）或重建连接 |

## 一个使用约束

`McpClient` 只能在 **async 上下文**里用——**不能配 `Agent.run_sync()`**。
`run_sync` 内部新建事件循环，与 MCP 连接绑定的循环不匹配。

```python
# ✅
async with McpClient.stdio(...) as client:
    await agent.run(task, settings=s)

# ❌ Event loop is closed / attached to a different loop
async with McpClient.stdio(...) as client:
    agent.run_sync(task, settings=s)
```

## 参考分析

| 框架 | 借鉴点 | 差异 |
| --- | --- | --- |
| **MCP 规范** | tools / resources / prompts；JSON-RPC over stdio/SSE | 我们只做 tools + stdio |
| **OpenAI Agents SDK** | `agents/mcp/` 独立子包 + `MCPServerStdio` 生命周期 | 我们用 `async with`，它用 close 回调 |
| **pi** | MCP 工具统一映射进 ToolRegistry | 一致 |

## 对应实现

> `src/sec/tools/mcp/` 下每个模块的公开符号（按定义顺序）。

**`src/sec/tools/mcp/bridge.py`** —— 一次 MCP 工具调用的结果（已归一化成文本）。
- `class McpCallResult`（L27） —— 一次 MCP 工具调用的结果（已归一化成文本）。
- `def tool_from_mcp`（L75） —— 把一个 MCP 工具描述映射成 `sec.tools.Tool`。

**`src/sec/tools/mcp/client.py`** —— MCP 连接的显式失败（未连接 / server 返回错误 / 协议不兼容）。
- `class McpError`（L59） —— MCP 连接的显式失败（未连接 / server 返回错误 / 协议不兼容）。
- `class OutcomeUnknownError`（L63） —— 请求**可能已在远端执行**，但本地没拿到结果（超时 / 传输中断）。
- `class CatalogDriftError`（L71） —— 工具目录在连接刷新后变了，旧 `Tool` 的参数 schema 可能已不匹配。
- `class ToolCatalog`（L76） —— 一次连接期的工具目录快照。
- `class McpClient`（L99） —— **连向**某个 MCP server 的客户端句柄。

## 相关

- [[tools/tool]]（`ToolSpec` / `ToolAnnotations` / `ToolExecutor`）
- [[tools/registry]]
- [[tools/工具总览]]
- [[runtime/resolver]]（`ResourceRef("mcp", ...)`）
