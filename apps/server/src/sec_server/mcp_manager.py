"""已连接的 MCP server 池。

## 为什么需要一个池

`McpClient` 是 `async with` 生命周期的（stdio 传输还会起子进程）。`api/tools`
里临时 `async with` 一次、连接后立刻关掉 = 每次刷新页面都重连、重拉目录。

所以：连接关系**长期持有**，存在 `app.state.mcp`，lifespan 退出时统一 `aclose()`。

对齐 `docs/notes/SecGoferServer/api.md` ③ 的设计。

## 关键决策

### ① 连接是**显式动作**，不自动连

启动时不读配置自动连所有 MCP server：一个挂了的 server 会拖慢整个启动
（最坏情况每个等 60s 超时）。用户点「连接」再等。

### ② 断开要真的关

`McpClient.__aexit__` 释放传输（stdio 会终止子进程）。只从字典里删掉
= 泄漏一个子进程。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sec.tools.mcp.client import McpClient

logger = logging.getLogger(__name__)

__all__ = ["McpConnection", "McpManager"]


@dataclass(slots=True)
class McpConnection:
    """一个已连接的 server + 它的传输配置（重连/展示用）。"""

    name: str
    transport: str
    """`stdio` / `sse` / `http`。"""
    target: str
    """stdio → `command args...`；sse/http → URL。"""
    client: McpClient
    tool_count: int = 0
    revision: str = ""
    generation: int = 0


@dataclass(slots=True)
class _Spec:
    name: str
    transport: str
    command: str = ""
    args: tuple[str, ...] = ()
    url: str = ""
    env: dict[str, str] = field(default_factory=dict)


class McpManager:
    """连接的 MCP server 池。"""

    def __init__(self) -> None:
        self._conns: dict[str, McpConnection] = {}

    # ── 查询 ──

    def list(self) -> list[McpConnection]:
        return list(self._conns.values())

    def get(self, name: str) -> McpConnection | None:
        return self._conns.get(name)

    # ── 连接 ──

    async def connect(
        self,
        *,
        name: str,
        transport: str = "stdio",
        command: str = "",
        args: tuple[str, ...] = (),
        url: str = "",
        env: dict[str, str] | None = None,
    ) -> McpConnection:
        if name in self._conns:
            raise ValueError(f"MCP server already connected: {name}")
        spec = _Spec(
            name=name, transport=transport, command=command, args=args, url=url, env=env or {}
        )

        if transport == "stdio":
            if not spec.command:
                raise ValueError("stdio 传输需要 command")
            client = McpClient.stdio(
                command=spec.command, args=list(spec.args), env=spec.env or None, name=name
            )
            target = " ".join((spec.command, *spec.args))
        elif transport == "sse":
            if not spec.url:
                raise ValueError("sse 传输需要 url")
            client = McpClient.sse(url=spec.url, name=name)
            target = spec.url
        elif transport == "http":
            if not spec.url:
                raise ValueError("http 传输需要 url")
            client = McpClient.http(url=spec.url, name=name)
            target = spec.url
        else:
            raise ValueError(f"unknown transport: {transport!r}")

        # 进 `async with` 之后连接才建立（stdio 会在这里起子进程）
        await client.__aenter__()
        try:
            tools = await client.list_tools()
        except Exception:
            # 连上了但拉不到目录 → 别留半死连接
            await client.aclose()
            raise

        conn = McpConnection(
            name=name,
            transport=transport,
            target=target,
            client=client,
            tool_count=len(tools),
            revision=client.catalog.revision,
            generation=client.generation,
        )
        self._conns[name] = conn
        logger.info("MCP connected: %s (%d tools)", name, len(tools))
        return conn

    async def disconnect(self, name: str) -> bool:
        conn = self._conns.pop(name, None)
        if conn is None:
            return False
        try:
            await conn.client.aclose()
        except Exception:  # noqa: BLE001 — 关停路径，别让异常挡住其它连接的清理
            logger.warning("MCP close failed: %s", name, exc_info=True)
        return True

    async def aclose(self) -> None:
        """lifespan 退出时统一关（stdio 子进程不关会变僵尸）。"""
        for name in list(self._conns):
            await self.disconnect(name)

    # ── 目录刷新 ──

    async def refresh(self, name: str) -> McpConnection:
        conn = self._conns.get(name)
        if conn is None:
            raise KeyError(name)
        tools = await conn.client.list_tools()
        conn.tool_count = len(tools)
        conn.revision = conn.client.catalog.revision
        conn.generation = conn.client.generation
        return conn

    async def all_tools(self) -> list[Any]:
        """所有已连接 server 的工具（`Tool` 对象，含 `ToolSpec` + annotations）。

        必须是 async：`list_tools()` 会 `ensure_connected()`（可能触发重连）。
        单个坏连接不影响整张清单 —— 用户在工具页看到 9 个而不是 10 个，
        比整页 500 好。
        """
        tools: list[Any] = []
        for conn in self._conns.values():
            try:
                tools.extend(await conn.client.list_tools())
            except Exception:  # noqa: BLE001
                logger.warning("MCP tool list failed: %s", conn.name, exc_info=True)
        return tools
