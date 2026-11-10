"""第 14 课用的最小 MCP server（**SSE 传输**）。

和 `mcp_demo_server.py` 的工具完全一样，区别只在传输：那个走 stdio（子进程管道），
这个走 HTTP + SSE（网络端口）。

跑法（教程脚本会自动拉起它，不用手动跑）：

    python tutorial/mcp_sse_server.py 8765

然后浏览器/另一个终端可以看 `http://127.0.0.1:8765/sse`（SSE 端点，需要 Accept 头）。

**和 stdio 的差别**：

| | stdio | sse |
| --- | --- | --- |
| 传输 | 子进程 stdin/stdout | HTTP（长连接） |
| 适用 | 本机工具 | 远程服务 / 多客户端共享 |
| 生命周期 | 跟着父进程 | 独立服务，可常驻 |
| 鉴权 | 无（进程隔离） | 靠 `headers=` 传 token |

**注意**：MCP 2025-03 起推荐 `streamable-http`（`McpClient.http`）。SSE 仍被广泛
支持（很多现存 server 只提供它），但新项目优先用 streamable-http。
"""

import sys

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations


def build(port: int) -> FastMCP:
    mcp = FastMCP("demo-sse", host="127.0.0.1", port=port)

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
    build(port).run(transport="sse")
