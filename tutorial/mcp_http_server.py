"""第 14 课用的最小 MCP server（**streamable-http 传输**）。

MCP 2025-03 起的推荐传输，取代旧式 SSE：

| | SSE（`transport="sse"`） | streamable-http（`transport="streamable-http"`） |
| --- | --- | --- |
| 端点 | `/sse` + `/messages/`（两段） | `/mcp`（单端点） |
| 协议 | 长连接 SSE + 独立 POST | 每次请求可独立，按需升级为流 |
| 断线恢复 | 靠 `Last-Event-ID` 重连 | 支持 session id / resumability |
| 状态 | 有状态（连接即会话） | 无状态友好（可水平扩展） |
| 现状 | 兼容保留 | **新项目首选** |

跑法（教程脚本会自动拉起它，不用手动跑）：

    python tutorial/mcp_http_server.py 8765
"""

import sys

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations


def build(port: int) -> FastMCP:
    mcp = FastMCP("demo-http", host="127.0.0.1", port=port)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def word_count(path: str) -> str:
        """统计文件的单词数。"""
        from pathlib import Path

        return str(len(Path(path).read_text(encoding="utf-8").split()))

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def echo(text: str) -> str:
        """原样返回输入。"""
        return text

    @mcp.tool()
    def boom() -> str:
        """总是失败（演示 is_error）。"""
        raise RuntimeError("这个工具故意失败")

    return mcp


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    build(port).run(transport="streamable-http")
