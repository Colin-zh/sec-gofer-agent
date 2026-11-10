"""MCP 适配器：把外部 Model Context Protocol 服务映射成本地 `Tool`。

`mcp` 是 sec 的**主依赖**——MCP 已是工具生态的通用协议，做成 optional extra
只会让用户多一步安装。

    from sec.tools.mcp import McpClient

    async with McpClient.stdio(
        command="npx", args=["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]
    ) as client:
        tools = await server.list_tools()        # (filesystem__read_file, ...)
        agent = Agent(name="a", tools=tools)
        result = await agent.run(task, settings=settings)

| 组件 | 职责 | 文档 |
| --- | --- | --- |
| `McpClient` | 连接生命周期 + `list_tools` / `call` | [[tools/mcp/client]] |
| `tool_from_mcp` | MCP Tool → `sec.tools.Tool`（schema + 注解映射） | [[tools/mcp/bridge]] |

**P0 范围**：仅 stdio 传输。SSE / http、重连退避、目录 revision 漂移检测见
[[tools/mcp/client]] 的 P1 清单。
"""

from __future__ import annotations

from sec.tools.mcp.bridge import McpCallResult, tool_from_mcp
from sec.tools.mcp.client import (
    CatalogDriftError,
    McpClient,
    McpError,
    OutcomeUnknownError,
    ToolCatalog,
)

__all__ = [
    "McpClient",
    "McpError",
    "McpCallResult",
    "CatalogDriftError",
    "OutcomeUnknownError",
    "ToolCatalog",
    "tool_from_mcp",
]
