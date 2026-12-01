"""第 14 课用的最小 MCP server（stdio）。

跑法（教程脚本会自动拉起它，不用手动跑）：
    python tutorial/mcp_demo_server.py
"""

from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

mcp = FastMCP("demo")


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def word_count(path: str) -> str:
    """统计文件的单词数（约等于行数，给个直观数字）。"""
    text = Path(path).read_text(encoding="utf-8")
    return str(len(text.split()))


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def echo(text: str) -> str:
    """原样返回输入。"""
    return text


@mcp.tool()
def boom() -> str:
    """总是失败（演示 is_error）。"""
    raise RuntimeError("这个工具故意失败")


if __name__ == "__main__":
    mcp.run()
