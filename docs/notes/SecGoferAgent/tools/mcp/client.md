---
tags: [tools, design, mcp]
所属模块: src/sec/tools/mcp/client.py
status: implemented
---

# MCP 客户端

> 对应源码：`src/sec/tools/mcp/client.py`（P0 已实现，仅 stdio）
>
> **已实现**：三种传输（stdio / sse / streamable-http）、超时、
> 目录 revision 漂移检测、惰性重连、三类错误区分。
> 下文「目标接口与代码映射」段是设计初衷的完整契约，实现与它对齐；
> 未覆盖的部分在文末「未实现」列出。

## 职责（先看这个）

维护与 MCP server 的连接，提供「发现工具 / 调用工具」两类操作。

## 实际 API

```python
from sec.tools.mcp import McpClient

# 三种传输
async with McpClient.stdio(command="npx", args=[...], name="fs") as client: ...
async with McpClient.sse("http://host:8000/sse", name="remote") as client: ...
async with McpClient.http("http://host:8000/mcp", name="remote") as client: ...

# 用法（三种一样）
tools = await client.list_tools()                 # tuple[Tool]，绑定当次 revision
tools = await client.list_tools(prefix="")        # 不加前缀
result = await client.call("read_file", {"path": "/tmp/a"})
resolver = client.resolver()                       # 给 DefaultToolResolver(mcp=)
client.catalog.revision                            # 目录指纹
server.generation                                  # 连接代次（每次重连 +1）
```

**`http()` 的自定义 header**：传 `http_client=httpx.AsyncClient(headers=...)`，
**该 client 的生命周期由调用方负责**（SDK 不 close 外部资源）。

### 为什么是 `async with`

| 方案 | 问题 |
| --- | --- |
| 懒连接（首次调工具时连） | 隐藏状态：连接何时断开不可见 |
| 进程级单例池 | 生命周期与 `run()` 不对齐；跨事件循环复用会炸 |
| **`async with`** | 显式、可预测，和 sec 其他资源一致 |

**代价**：不能配 `Agent.run_sync()`（它内部新建 loop，与连接绑定的 loop 不匹配）。

### 超时语义

`asyncio.wait_for` 只限制**本地等待**，超时抛 `OutcomeUnknownError`：

```
MCP tool 'slow' timed out after 0.5s; remote side effects unknown — verify before retrying
```

**不自动重试**——MCP 没有幂等保证，请求可能已经在远端执行了。

**注意**：超时后连接被标记为 `needs_reconnect`，**下一次调用会先重连**
（惰性），而不是在失败的那次调用里重试。

## 三类失败

| 错误 | 触发 | 处置 |
| --- | --- | --- |
| `McpError` | 未连接 / server 返回 `isError` | 可重试 |
| `CatalogDriftError` | 用旧目录的 `Tool` 调新连接 | 重新 `list_tools()` |
| **`OutcomeUnknownError`** | 超时 / 传输中断（请求可能已执行） | **核对远端状态，别重放** |

## 目录 revision

`ToolCatalog.revision` = `sha256(name + description + inputSchema)` 前 12 位。

- **不含 annotations**：hint 变化不影响调用参数
- `list_tools()` 返回的 `Tool` 绑定当次 revision
- 调用时比对 → 不一致抛 `CatalogDriftError`（而不是把旧参数发给新定义）

## 惰性重连

```python
async with McpClient.stdio(..., max_reconnects=3, reconnect_backoff=0.2) as client:
    await client.call("crash", {})     # OutcomeUnknownError（server 崩溃）
    await client.call("echo", {...})   # 自动重连成功，generation +1
```

**为什么是「下一次」而不是「本次重试」**：本次请求可能已在远端执行，
重放有副作用风险。重连只保证「下一次调用能通」。

退避：`backoff × attempt`（0.2s / 0.4s / 0.6s），不做抖动——
SDK 场景下重连次数很少，抖动收益低于复杂度成本。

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
| 重连策略 | 复用 [[retry]] 的退避 + 上限；重新初始化并刷新工具目录 | 连接恢复不代表旧会话或工具定义仍有效 |
| 超时 | 每次调用可配，默认 60s | 工具可能慢 |

## 目标接口与状态（未实现）

当前 `src/sec/tools/mcp/client.py` 只有模块说明，没有 client、transport 或错误类型实现；安装 `mcp`（主依赖） 也不代表此 SDK adapter 已实现。以下代码是目标边界示意，不是当前可运行 API。协议 SDK 的具体 session/transport 类型应在实现时由 adapter 封装，不向上层泄漏。

```python
from dataclasses import dataclass
from enum import StrEnum
from typing import Mapping, Protocol


class ClientState(StrEnum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    READY = "ready"
    CLOSING = "closing"
    CLOSED = "closed"


@dataclass(frozen=True)
class McpToolDescriptor:
    name: str
    description: str
    input_schema: dict[str, object]
    annotations: Mapping[str, bool]


@dataclass(frozen=True)
class ToolCatalog:
    protocol_version: str
    revision: str
    tools: tuple["McpToolDescriptor", ...]


@dataclass(frozen=True)
class McpCallResult:
    text: str
    is_error: bool


class McpClientError(Exception):
    """Base for explicit protocol, transport, and lifecycle failures."""


class ProtocolVersionError(McpClientError):
    pass


class CatalogDriftError(McpClientError):
    pass


class OutcomeUnknownError(McpClientError):
    """A request may have run remotely, but no final result was received."""


class McpSession(Protocol):
    async def initialize(self) -> str: ...
    async def list_tools(self) -> tuple["McpToolDescriptor", ...]: ...
    async def call_tool(
        self, name: str, arguments: dict[str, object], *, timeout: float
    ) -> McpCallResult: ...
    async def close(self) -> None: ...


class McpClient(Protocol):
    @property
    def state(self) -> ClientState: ...

    @property
    def catalog(self) -> ToolCatalog: ...

    async def connect(self) -> ToolCatalog: ...
    async def refresh_tools(self) -> ToolCatalog: ...
    async def call(
        self,
        tool_name: str,
        arguments: dict[str, object],
        *,
        catalog_revision: str,
        timeout: float = 60.0,
    ) -> McpCallResult: ...
    async def close(self) -> None: ...
```

`connect()` 建立一个 server 对应的会话，完成 `initialize` 和首次 `tools/list`，成功后才进入 `READY` 并发布不可变目录快照。`catalog_revision` 标识这份定义快照；调用方基于旧快照发起调用时，若当前连接已经刷新或重连得到不同目录，client 应在发送请求前以 `CatalogDriftError` 拒绝，而不是悄悄把旧参数交给新定义。Revision 可由规范化后的工具 schema、服务身份及协议版本生成；它不是服务端数据版本或执行去重键。

会话断开后状态回到 `DISCONNECTED`，通过有限次数、带抖动的指数退避重新连接、重新 `initialize` 并刷新目录。收到不兼容协议版本应报告 `ProtocolVersionError` 并保持不可用；工具目录变化应发布新 revision，由调用方重新装配/呈现工具。`close()` 幂等地停止重连并关闭传输；关闭与连接竞争时，连接完成不得将状态回写为 `READY`。取消请求尽力转发 MCP cancellation 通知，但不保证远端工作已停止。

### 错误、重连与调用恢复

- 传输建立、握手、协议版本、目录发现、超时、远端 tool error、取消和本地关闭应是可区分的错误/结果；不得把传输故障转换成成功的空工具列表或空结果。
- 连接失败可以按退避策略重试；工具调用只有在 transport 能证明请求尚未发送时才可自动重试。
- 请求可能已发送而响应丢失、调用超时或断连时，返回/抛出 `OutcomeUnknownError` 并保留关联信息。MCP 通用调用没有恰好一次或服务端幂等保证，**不得盲目重放可能有副作用的工具调用**。由上层根据操作语义人工/业务性核验后决定恢复。
- 每次调用都受超时约束。超时只限制本地等待；除非远端确认取消或查询到最终状态，不可推断副作用未发生。
- 同一 client 的目录快照、连接代次与状态转换须串行化，避免重连期间旧 session 的响应覆盖新目录。

依赖方向为 transport adapter → MCP protocol SDK，`McpClient` 拥有单一 session 生命周期，Bridge 只使用 client 的稳定接口。建议测试：握手与不兼容版本、初始化后发现、断连重连与目录 revision 漂移、失败重试上限/抖动、关闭时阻止重连、取消尽力通知、响应丢失转为 outcome unknown 且不重放调用、旧目录调用在发送前被拒绝。

## 对应实现

> `src/sec/tools/mcp/client.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 59 | `class McpError` | MCP 连接的显式失败（未连接 / server 返回错误 / 协议不兼容）。 |
| 63 | `class OutcomeUnknownError` | 请求**可能已在远端执行**，但本地没拿到结果（超时 / 传输中断）。 |
| 71 | `class CatalogDriftError` | 工具目录在连接刷新后变了，旧 `Tool` 的参数 schema 可能已不匹配。 |
| 76 | `class ToolCatalog` | 一次连接期的工具目录快照。 |
| 99 | `class McpClient` | **连向**某个 MCP server 的客户端句柄。 |

## 相关

- [[mcp总览]]（MOC）
- [[bridge]]
