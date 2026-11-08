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
| 重连策略 | 复用 [[retry]] 的退避 + 上限；重新初始化并刷新工具目录 | 连接恢复不代表旧会话或工具定义仍有效 |
| 超时 | 每次调用可配，默认 60s | 工具可能慢 |

## 目标接口与状态（未实现）

当前 `src/sec/tools/mcp/client.py` 只有模块说明，没有 client、transport 或错误类型实现；安装 `mcp` extra 也不代表此 SDK adapter 已实现。以下代码是目标边界示意，不是当前可运行 API。协议 SDK 的具体 session/transport 类型应在实现时由 adapter 封装，不向上层泄漏。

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

## 相关

- [[mcp总览]]（MOC）
- [[bridge]]
