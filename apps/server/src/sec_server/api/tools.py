"""工具清单 + MCP server 管理。

设计见 `docs/notes/SecGoferServer/api.md` ③。

两类工具同一个清单：

| 来源 | 怎么来的 |
| --- | --- |
| 内置 | `ToolRegistry`（`read` / `write` / `bash` …） |
| MCP | 已连接 server 的目录（名字带 `<server>__` 前缀） |

**`ToolAnnotations` 要露出来**：它决定「能不能并行 / 要不要审批」——用户看工具页
就是想搞清这个，只给 `name + description` 等于没说。
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from sec_server.deps import McpDep, RunsDep, UserDep

router = APIRouter(tags=["tools"])


# ── 模型 ────────────────────────────────────────────────


class AnnotationsOut(BaseModel):
    read_only: bool
    destructive: bool
    idempotent: bool
    open_world: bool


class ToolOut(BaseModel):
    name: str
    description: str
    source: Literal["builtin", "mcp"]
    server: str = ""
    """MCP 工具属于哪个 server（内置为空）。"""
    annotations: AnnotationsOut
    parameters: dict[str, Any] = Field(default_factory=dict)


class ToolsOut(BaseModel):
    items: list[ToolOut]
    incoming: list[ToolOut]
    """**发给模型的**那份清单（`run()` 实际用的），可能比 `items` 少：
    技能工具、`model_only` 之外的部分要经过暴露策略筛选。"""


class McpConnectBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    transport: Literal["stdio", "sse", "http"] = "stdio"
    command: str = ""
    args: list[str] = Field(default_factory=list)
    url: str = ""
    env: dict[str, str] = Field(default_factory=dict)


class McpServerOut(BaseModel):
    name: str
    transport: str
    target: str
    tool_count: int
    revision: str
    generation: int


class McpServersOut(BaseModel):
    items: list[McpServerOut]


# ── 工具 ────────────────────────────────────────────────


def _builtin_tools() -> list[Any]:
    """内置工具对象（不含 MCP）。

    `ALL_BUILTINS` 是**名字元组**，要工具对象得走 `BUILTIN_TOOLS`。
    """
    from sec.tools.builtins import BUILTIN_TOOLS

    return list(BUILTIN_TOOLS.values())


def _tool_out(tool: Any, *, source: str, server: str = "") -> ToolOut:
    spec = tool.spec
    ann = tool.annotations
    return ToolOut(
        name=spec.name,
        description=spec.description,
        source=source,  # type: ignore[arg-type]
        server=server,
        annotations=AnnotationsOut(
            read_only=ann.read_only,
            destructive=ann.destructive,
            idempotent=ann.idempotent,
            open_world=ann.open_world,
        ),
        parameters=spec.parameters,
    )


def _server_of(name: str) -> str:
    """MCP 工具名是 `<server>__<tool>`（`tool_from_mcp` 的默认前缀）。"""
    return name.split("__", 1)[0] if "__" in name else ""


# ── 端点 ────────────────────────────────────────────────


@router.get("/tools")
async def list_tools(mcp: McpDep, runs: RunsDep, user_id: UserDep) -> ToolsOut:
    items: list[ToolOut] = [_tool_out(t, source="builtin") for t in _builtin_tools()]

    # MCP：只列**已连接**的。连接是显式动作（见 `mcp_manager.py`）
    for tool in await mcp.all_tools():
        items.append(_tool_out(tool, source="mcp", server=_server_of(tool.spec.name)))

    # 当前 registry 实际会发给模型的那份（含当前 agent 的工具）
    incoming: list[ToolOut] = []
    try:
        registry = runs.agent_factory("", user_id).registry()
        for spec in registry.specs():
            tool = registry.get(spec.name)
            if tool is not None:
                incoming.append(_tool_out(tool, source="builtin"))
    except Exception:  # noqa: BLE001 — 没有默认 agent 时列表照常返回
        incoming = []

    return ToolsOut(items=items, incoming=incoming)


@router.get("/tools/{name}")
async def get_tool(name: str, mcp: McpDep) -> ToolOut:
    for tool in _builtin_tools():
        if tool.spec.name == name:
            return _tool_out(tool, source="builtin")
    for tool in await mcp.all_tools():
        if tool.spec.name == name:
            return _tool_out(tool, source="mcp", server=_server_of(name))
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"tool not found: {name}")


@router.get("/mcp/servers")
async def list_mcp(mcp: McpDep) -> McpServersOut:
    return McpServersOut(
        items=[
            McpServerOut(
                name=c.name,
                transport=c.transport,
                target=c.target,
                tool_count=c.tool_count,
                revision=c.revision,
                generation=c.generation,
            )
            for c in mcp.list()
        ]
    )


@router.post("/mcp/servers", status_code=status.HTTP_201_CREATED)
async def connect_mcp(body: McpConnectBody, mcp: McpDep) -> McpServerOut:
    try:
        conn = await mcp.connect(
            name=body.name,
            transport=body.transport,
            command=body.command,
            args=tuple(body.args),
            url=body.url,
            env=body.env,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — 连不上要给出原因，不是 500
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"{type(exc).__name__}: {exc}") from exc
    return McpServerOut(
        name=conn.name,
        transport=conn.transport,
        target=conn.target,
        tool_count=conn.tool_count,
        revision=conn.revision,
        generation=conn.generation,
    )


@router.delete("/mcp/servers/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect_mcp(name: str, mcp: McpDep) -> None:
    if not await mcp.disconnect(name):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"MCP server not connected: {name}")


@router.post("/mcp/servers/{name}/refresh")
async def refresh_mcp(name: str, mcp: McpDep) -> McpServerOut:
    """重新拉目录（server 端换了工具集时用）。"""
    try:
        conn = await mcp.refresh(name)
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"not connected: {name}") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"{type(exc).__name__}: {exc}") from exc
    return McpServerOut(
        name=conn.name,
        transport=conn.transport,
        target=conn.target,
        tool_count=conn.tool_count,
        revision=conn.revision,
        generation=conn.generation,
    )


__all__ = ["router"]
