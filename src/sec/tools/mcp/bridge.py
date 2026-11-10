"""MCP 工具 → `sec.tools.Tool` 的桥接。

职责只做两件事：
1. **映射**：MCP 的 `Tool`（JSON Schema + annotations）→ `sec.tools.ToolSpec` / `ToolAnnotations`
2. **转发**：`_McpExecutor` 把调用交给 `McpClient.call()`（不自己管连接）

不拥有连接、不做重试、不解析目录版本——那些是 [[tools/mcp/client]] 的事。
所以本模块不 import `client`，依赖方向是 `client → bridge`。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sec.messages.content import ToolResultContent
from sec.tools.executor import ToolContext
from sec.tools.tool import Tool, ToolAnnotations, ToolSpec

type CallTool = Callable[..., Awaitable["McpCallResult"]]
"""`(远端工具名, 参数, *, catalog_revision=) → 结果`。由 `McpClient` 提供。"""
"""`(远端工具名, 参数) → 结果`。由 `McpClient` 提供，bridge 只管转发。"""


@dataclass(frozen=True, slots=True)
class McpCallResult:
    """一次 MCP 工具调用的结果（已归一化成文本）。"""

    text: str
    is_error: bool = False


class _McpExecutor:
    """把 `sec.tools.Tool.run()` 转发到 MCP。

    用专用的执行器而不是 `Tool.from_callable`：MCP 工具没有 Python 函数签名，
    schema 已经由 server 提供（`tools/list` 的 `inputSchema`）。
    """

    def __init__(
        self, remote_name: str, call: CallTool, catalog_revision: str | None = None
    ) -> None:
        self._remote_name = remote_name
        self._call = call
        self._catalog_revision = catalog_revision

    async def run(self, arguments: dict[str, Any], context: ToolContext) -> ToolResultContent:
        result = await self._call(
            self._remote_name, arguments, catalog_revision=self._catalog_revision
        )
        return ToolResultContent(
            tool_use_id=context.tool_use_id or "",
            content=result.text,
            is_error=result.is_error,
        )


def _annotations(raw: Any) -> ToolAnnotations:
    """MCP annotations → 本地注解。

    **保守缺省**：`readOnlyHint` 缺失 → `read_only=False`（不假设只读）。
    hint 只是提示，不是授权边界——真正的约束在护栏和 host 白名单。
    """
    if raw is None:
        return ToolAnnotations(destructive=True, open_world=True)
    return ToolAnnotations(
        read_only=bool(getattr(raw, "readOnlyHint", False)),
        destructive=bool(getattr(raw, "destructiveHint", True)),
        idempotent=bool(getattr(raw, "idempotentHint", False)),
        open_world=bool(getattr(raw, "openWorldHint", True)),
    )


def tool_from_mcp(
    *,
    server_name: str,
    remote: Any,
    call: CallTool,
    prefix: str = "{server}__",
    catalog_revision: str | None = None,
) -> Tool:
    """把一个 MCP 工具描述映射成 `sec.tools.Tool`。

    Args:
        server_name: server 标识，用于默认前缀（`filesystem__read_file`）。
        remote: `mcp.types.Tool`（`name` / `description` / `inputSchema` / `annotations`）。
        call: 转发器（`McpClient.call`）。
        prefix: 名字模板，默认 `"{server}__"`。传 `""` 关掉前缀。
            **为什么双下划线**：单下划线分不清 server 与工具边界
            （`fs_read_file` 是哪段？）。
        catalog_revision: 这份定义来自哪个目录快照；调用时用于漂移检测。

    Returns:
        `Tool`：`spec.parameters` 直接用 MCP 的 `inputSchema`（已经是 JSON Schema）。
    """
    remote_name = str(remote.name)
    local_name = f"{prefix.format(server=server_name)}{remote_name}" if prefix else remote_name
    description = str(getattr(remote, "description", "") or f"MCP tool from {server_name}")

    return Tool(
        spec=ToolSpec(
            name=local_name,
            description=description,
            parameters=dict(getattr(remote, "inputSchema", None) or {"type": "object"}),
        ),
        executor=_McpExecutor(remote_name, call, catalog_revision),
        annotations=_annotations(getattr(remote, "annotations", None)),
    )
