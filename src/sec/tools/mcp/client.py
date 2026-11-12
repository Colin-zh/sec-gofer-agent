"""MCP 客户端：一个 server 一个连接，生命周期显式（`async with`）。

    async with McpClient.stdio(command="npx", args=["-y", "@mcp/server-fs", "/tmp"]) as client:
        tools = await client.list_tools()
        agent = Agent(name="a", tools=tools)
        await agent.run(task, settings=settings)

## 传输

| 构造 | 场景 |
| --- | --- |
| `McpClient.stdio(command=..., args=...)` | 本地 server（子进程，最常见） |
| `McpClient.sse(url=...)` | 远程 server（旧式 SSE） |
| `McpClient.http(url=...)` | 远程 server（streamable-http，MCP 2025-03 起推荐） |

## 为什么是 `async with` 而不是懒连接 / 连接池

| 方案 | 问题 |
| --- | --- |
| 懒连接（首次调工具时连） | 隐藏状态：连接何时断开不可见 |
| 进程级单例池 | 生命周期与 `run()` 不对齐；跨事件循环复用会炸 |
| **`async with`** | 显式、可预测，和 sec 其他资源一致 |

**代价**：不能配 `Agent.run_sync()`（`run_sync` 内部新建事件循环，与连接绑定的不匹配）。

## 三类失败要区分

| 错误 | 含义 | 能否重试 |
| --- | --- | --- |
| `McpError`（未连接 / server 返回 isError） | 请求没发出去，或远端明确拒绝 | 可以 |
| `CatalogDriftError` | 工具目录变了，旧 `Tool` 的参数可能不匹配 | 重新 `list_tools()` |
| **`OutcomeUnknownError`** | 请求可能已在远端执行，但没拿到结果（超时/断连） | **不能盲目重放** |

第三类最关键：MCP 通用调用**没有幂等保证**，重放一个退款可能退两次。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from sec.tools.mcp.bridge import McpCallResult, tool_from_mcp
from sec.tools.tool import Tool

type TransportFactory = Callable[[], Any]
"""返回 async context manager，yield `(read, write)` 或 `(read, write, session_id_getter)`。"""


class McpError(Exception):
    """MCP 连接的显式失败（未连接 / server 返回错误 / 协议不兼容）。"""


class OutcomeUnknownError(McpError):
    """请求**可能已在远端执行**，但本地没拿到结果（超时 / 传输中断）。

    **不要盲目重放**：MCP 通用调用没有幂等保证。要么让业务方核对远端状态，
    要么只对「明确无副作用」的只读工具重试。
    """


class CatalogDriftError(McpError):
    """工具目录在连接刷新后变了，旧 `Tool` 的参数 schema 可能已不匹配。"""


@dataclass(frozen=True, slots=True)
class ToolCatalog:
    """一次连接期的工具目录快照。

    `revision` 是**定义指纹**（name + description + inputSchema 的 hash），
    不是服务端数据版本。用来在调用时发现「这份 Tool 是旧目录的」。
    """

    revision: str
    tools: tuple[Any, ...] = ()


@dataclass
class _State:
    """可变连接状态（放一起方便原子替换）。"""

    stack: AsyncExitStack | None = None
    session: Any = None
    catalog: ToolCatalog | None = None
    generation: int = 0  # 每次重连 +1（诊断用）
    needs_reconnect: bool = False
    reconnects: list[float] = field(default_factory=list)  # 每次成功的重连耗时


class McpClient:
    """**连向**某个 MCP server 的客户端句柄。

    用 `McpClient.stdio/sse/http` 构造，`async with` 里才有连接。
    退出时关闭 session 并释放传输（stdio 会终止子进程）。

    **这不是 server 实现**：本 SDK 不把 sec 的工具暴露成 MCP server。
    名字里的「MCP」+ `stdio/sse/http` 都在描述**传输方式**，对象本身是客户端。
    """

    def __init__(
        self,
        transport: TransportFactory,
        *,
        name: str = "mcp",
        timeout: float = 60.0,
        max_reconnects: int = 3,
        reconnect_backoff: float = 0.2,
    ) -> None:
        self._transport = transport
        self._name = name
        self._timeout = timeout
        self._max_reconnects = max_reconnects
        self._backoff = reconnect_backoff
        self._state = _State()

    # ---- 构造（三种传输） ----

    @classmethod
    def stdio(
        cls,
        *,
        command: str,
        args: Sequence[str] = (),
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        name: str = "mcp",
        timeout: float = 60.0,
        max_reconnects: int = 3,
        reconnect_backoff: float = 0.2,
    ) -> McpClient:
        """本地 server：子进程 + stdio（最常见）。"""
        params = StdioServerParameters(command=command, args=list(args), env=env, cwd=cwd)
        return cls(
            lambda: stdio_client(params),
            name=name,
            timeout=timeout,
            max_reconnects=max_reconnects,
            reconnect_backoff=reconnect_backoff,
        )

    @classmethod
    def sse(
        cls,
        url: str,
        *,
        headers: dict[str, Any] | None = None,
        name: str = "mcp",
        timeout: float = 60.0,
        read_timeout: float = 300.0,
        max_reconnects: int = 3,
        reconnect_backoff: float = 0.2,
    ) -> McpClient:
        """远程 server：SSE（旧式，MCP 2024-11 起的传输）。"""
        return cls(
            lambda: sse_client(url, headers=headers, sse_read_timeout=read_timeout),
            name=name,
            timeout=timeout,
            max_reconnects=max_reconnects,
            reconnect_backoff=reconnect_backoff,
        )

    @classmethod
    def http(
        cls,
        url: str,
        *,
        http_client: Any = None,
        name: str = "mcp",
        timeout: float = 60.0,
        max_reconnects: int = 3,
        reconnect_backoff: float = 0.2,
    ) -> McpClient:
        """远程 server：streamable-http（MCP 2025-03 起推荐）。

        需要自定义 header / 认证时传 `http_client=httpx.AsyncClient(headers=...)`——
        **该 client 的生命周期由调用方负责**（SDK 不替你 close 外部传入的客户端）。
        """
        return cls(
            lambda: streamable_http_client(url, http_client=http_client),
            name=name,
            timeout=timeout,
            max_reconnects=max_reconnects,
            reconnect_backoff=reconnect_backoff,
        )

    # ---- 生命周期 ----

    async def __aenter__(self) -> McpClient:
        await self._connect()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self._disconnect()

    async def aclose(self) -> None:
        """显式关闭（等价 `__aexit__`）。

        `async with` 之外长期持有连接时（server 的连接池）需要它：
        `__aexit__` 是上下文管理协议，直接调是「借用别人的接口」。
        """
        await self._disconnect()

    @property
    def name(self) -> str:
        return self._name

    @property
    def connected(self) -> bool:
        return self._state.session is not None and not self._state.needs_reconnect

    @property
    def catalog(self) -> ToolCatalog:
        """当前目录快照。未连接时抛错（不返回空目录——空目录会被误当成「没工具」）。"""
        self._require_connected()
        assert self._state.catalog is not None
        return self._state.catalog

    @property
    def generation(self) -> int:
        """连接代次（每次重连 +1）。诊断「这份 Tool 来自第几次连接」用。"""
        return self._state.generation

    async def _connect(self) -> None:
        stack = AsyncExitStack()
        try:
            streams = await stack.enter_async_context(self._transport())
            read, write = streams[0], streams[1]  # streamable-http 会多给 session_id getter
            session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            result = await session.list_tools()
        except BaseException:
            await stack.aclose()
            raise
        self._state = _State(
            stack=stack,
            session=session,
            catalog=ToolCatalog(revision=_revision(result.tools), tools=tuple(result.tools)),
            generation=self._state.generation + 1,
        )

    async def _disconnect(self) -> None:
        # 保留 generation 与 reconnects 历史（诊断用），只清连接
        state, self._state = (
            self._state,
            _State(
                generation=self._state.generation,
                reconnects=list(self._state.reconnects),
            ),
        )
        if state.stack is not None:
            await state.stack.aclose()

    async def _ensure_connected(self) -> None:
        """惰性重连：上一次调用发现连接坏了，下次用之前修好它。

        **不在失败的那次调用里重试**——那个请求可能已经在远端执行了
        （见 `OutcomeUnknownError`）。重连只保证「下一次调用能通」。
        """
        if self._state.session is not None and not self._state.needs_reconnect:
            return
        if self._state.stack is None and self._state.session is None:
            raise McpError(
                f"MCP server {self._name!r} is not connected; "
                "use `async with McpClient.stdio(...) as client:`"
            )
        last_exc: Exception | None = None
        for attempt in range(1, self._max_reconnects + 1):
            await asyncio.sleep(self._backoff * attempt)
            try:
                await self._disconnect()
                await self._connect()
            except Exception as exc:  # noqa: BLE001 - 重连失败继续退避
                last_exc = exc
                continue
            self._state.reconnects.append(self._backoff * attempt)
            return
        raise McpError(
            f"MCP server {self._name!r} reconnect failed after {self._max_reconnects} attempts"
        ) from last_exc

    # ---- 发现 ----

    async def list_tools(self, *, prefix: str = "{server}__") -> tuple[Tool, ...]:
        """把 server 的工具目录映射成本地 `Tool`（每个绑定当前的 revision）。

        **没有 `timeout` 参数**：超时是「每次 `call` 」的属性，在 `McpClient`
        构造或 `call(timeout=)` 上设——放在这里会是假参数（工具对象无法携带）。
        """
        await self._ensure_connected()
        catalog = self.catalog
        return tuple(
            tool_from_mcp(
                server_name=self._name,
                remote=remote,
                call=self.call,
                prefix=prefix,
                catalog_revision=catalog.revision,
            )
            for remote in catalog.tools
        )

    def resolver(self, *, prefix: str = "{server}__") -> Callable[[str], Tool]:
        """给 `DefaultToolResolver(mcp=...)` 用的**同步**回调。

        接受 `"server:tool"` 或 `"tool"`；返回的 `Tool` 绑定当次目录的 revision。
        未连接时抛 `McpError`（resolver 是同步的，不能 await 重连）。
        """
        self._require_connected()
        assert self._state.catalog is not None
        catalog = self._state.catalog
        by_remote = {str(remote.name): remote for remote in catalog.tools}

        def resolve(target: str) -> Tool:
            server, _, tool_name = target.partition(":")
            if tool_name and server != self._name:
                raise McpError(f"this connection is {self._name!r}, cannot resolve {target!r}")
            key = tool_name or server
            remote = by_remote.get(key)
            if remote is None:
                raise McpError(
                    f"unknown MCP tool {key!r} on {self._name!r}; available: {sorted(by_remote)}"
                )
            return tool_from_mcp(
                server_name=self._name,
                remote=remote,
                call=self.call,
                prefix=prefix,
                catalog_revision=catalog.revision,
            )

        return resolve

    # ---- 调用 ----

    async def call(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        timeout: float | None = None,  # noqa: ASYNC109 — 只包远端调用
        catalog_revision: str | None = None,
    ) -> McpCallResult:
        """调用远端工具，返回归一化文本。

        `catalog_revision`：这份 `Tool` 是哪个目录快照来的。和当前目录不一致时拒绝
        （参数 schema 可能已变），抛 `CatalogDriftError`。

        超时 / 传输中断抛 `OutcomeUnknownError`——**不要盲目重试**。
        """
        await self._ensure_connected()
        if catalog_revision is not None and catalog_revision != self.catalog.revision:
            raise CatalogDriftError(
                f"MCP tool {tool!r} on {self._name!r} belongs to catalog "
                f"{catalog_revision!r}, but the connection now has "
                f"{self.catalog.revision!r}; call list_tools() again"
            )
        limit = timeout if timeout is not None else self._timeout
        session = self._state.session
        try:
            result = await asyncio.wait_for(session.call_tool(tool, arguments or {}), timeout=limit)
        except TimeoutError as exc:
            # 请求已发（session 内部已写入），远端可能执行了
            self._state.needs_reconnect = True
            raise OutcomeUnknownError(
                f"MCP tool {tool!r} on {self._name!r} timed out after {limit}s; "
                "remote side effects unknown — verify before retrying"
            ) from exc
        except McpError:
            raise
        except Exception as exc:  # noqa: BLE001 — 传输/协议错误
            # 无法区分「发送前」和「发送后」，保守按 outcome unknown 处理
            self._state.needs_reconnect = True
            raise OutcomeUnknownError(
                f"MCP tool {tool!r} on {self._name!r} failed mid-flight ({type(exc).__name__}: "
                f"{exc}); remote side effects unknown — verify before retrying"
            ) from exc
        return _normalize(result)

    def _require_connected(self) -> None:
        if self._state.session is None:
            raise McpError(
                f"MCP server {self._name!r} is not connected; "
                "use `async with McpClient.stdio(...) as client:`"
            )


def _revision(tools: Sequence[Any]) -> str:
    """目录指纹：`name + description + inputSchema` 的稳定 hash。

    **不含** annotations——hint 变化不影响调用参数，不该触发漂移。
    """
    payload = [
        {
            "name": str(getattr(t, "name", "")),
            "description": str(getattr(t, "description", "") or ""),
            "inputSchema": getattr(t, "inputSchema", None) or {},
        }
        for t in tools
    ]
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def _normalize(result: Any) -> McpCallResult:
    """`CallToolResult` → 文本 + is_error。

    非文本内容（图片/资源）用占位符——`ToolResultContent.content` 是纯文本，
    二进制得由调用方按 URI 自己取。
    """
    parts: list[str] = []
    for block in getattr(result, "content", None) or ():
        kind = getattr(block, "type", "")
        if kind == "text":
            parts.append(str(getattr(block, "text", "")))
        elif kind == "image":
            parts.append(f"[image: {getattr(block, 'mimeType', 'unknown')}]")
        elif kind == "resource":
            uri = getattr(getattr(block, "resource", None), "uri", "")
            parts.append(f"[resource: {uri}]")
        else:
            parts.append(f"[{kind or 'unknown'} content]")
    text = "\n".join(part for part in parts if part)
    if not text and getattr(result, "structuredContent", None) is not None:
        text = str(result.structuredContent)
    return McpCallResult(text=text, is_error=bool(getattr(result, "isError", False)))
