"""第 14 课：接入 MCP（把外部工具变成你自己的工具）。

演示**三种传输**（工具完全一样，只是连接方式不同）：

| 传输 | 命令 | 说明 |
| --- | --- | --- |
| stdio | 无参数 | 子进程管道（本机工具，最常见） |
| sse | `--sse` | 旧式 HTTP 长连接（MCP 2024-11） |
| http | `--http` | streamable-http（MCP 2025-03 起推荐） |

跑法：

    uv run python tutorial/14-mcp.py            # 只跑 stdio
    uv run python tutorial/14-mcp.py --http     # 只跑 streamable-http
    uv run python tutorial/14-mcp.py --sse      # 只跑 sse
    uv run python tutorial/14-mcp.py --all      # 三个都跑

需要 `uv sync`（`mcp` 是主依赖，不需要 --extra）
"""

import asyncio
import socket
import sys
from pathlib import Path

from sec import Agent, Settings
from sec.tools.mcp import McpClient

SERVER = Path(__file__).parent / "mcp_demo_server.py"
SSE_SERVER = Path(__file__).parent / "mcp_sse_server.py"
HTTP_SERVER = Path(__file__).parent / "mcp_http_server.py"


async def demo_stdio(settings: Settings) -> None:
    """stdio：最常用。Server 是本地子进程，退出 `async with` 就被杀掉。"""

    # ① `async with` = 连接生命周期（起子进程 + initialize + tools/list）
    async with McpClient.stdio(
        command=sys.executable,  # 用当前解释器（同 venv，才有 mcp 包）
        args=[str(SERVER)],
        name="demo",  # 工具名前缀用它
        timeout=60.0,
    ) as client:
        # ② 发现：MCP 的目录 → 本地 Tool（schema / 注解都搬过来）
        tools = await client.list_tools()
        print("① 发现的工具（MCP server 提供的）：")
        for tool in tools:
            print(
                f"  {tool.spec.name:20s} "
                f"read_only={tool.annotations.read_only!s:5s} "
                f"{tool.spec.description[:24]}"
            )

        print(f"\n② 目录指纹: {client.catalog.revision}  （连接代次: {client.generation}）")

        # ③ 交给 Agent：loop 不感知 MCP，它只看见普通 Tool
        agent = Agent(
            name="assistant",
            instructions="需要数字时用工具算，最后用一句话回答。",
            tools=tools,
        )
        target = Path("pyproject.toml").resolve()  # noqa: ASYNC240 — 单次 stat，不阻塞
        result = await agent.run(
            f"用 word_count 数一下 {target} 有多少个词？",
            settings=settings,
        )
        print("\n③ Agent 回答:", (result.final.text if result.final else "（无）")[:80])
        print("   模型调了:", _tool_names(result.messages))

        # ④ 直接调用（不经 Agent）——调试或写脚本时常用
        ok = await client.call("echo", {"text": "hello mcp"})
        bad = await client.call("boom", {})
        print("\n④ 直接调用:")
        print(f"   echo → {ok.text!r}  is_error={ok.is_error}")
        print(f"   boom → {bad.text!r}")
        print(f"         is_error={bad.is_error}  ← 远端失败不抛异常，变成工具结果")

    # ⑤ 退出 `async with` 后连接已关闭（子进程被终止）
    print("\n⑤ 退出后 connected =", client.connected)


def _tool_names(messages: object) -> list[str]:
    """从消息链里取工具调用名。"""
    names: list[str] = []
    for message in messages:  # type: ignore[union-attr]
        if getattr(message, "role", "") == "assistant" and message.has_tool_use():
            names.extend(use.name for use in message.tool_uses)
    return names


# ── ② SSE 传输 ─────────────────────────────────────────


def _free_port() -> int:
    """要一个当前空闲的端口（避免和用户已跑的服务撞）。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _wait_port(host: str, port: int) -> None:
    """轮询直到端口可连（server 起来需要 1~3 秒）。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 15.0
    while loop.time() < deadline:
        try:
            _, writer = await asyncio.open_connection(host, port)
            writer.close()
            await writer.wait_closed()
            return
        except OSError:
            await asyncio.sleep(0.2)
    raise TimeoutError(f"MCP SSE server did not start on {host}:{port}")


async def demo_remote(kind: str) -> None:
    """远程传输：`sse`（旧）或 `http`（streamable-http，新）。

    和 stdio 的差别只在 `McpClient.sse(url)` / `McpClient.http(url)` vs
    `McpClient.stdio(command=)`——拿到 `McpClient` 之后的
    `list_tools()` / `call()` / `resolver()` 完全一样。
    """
    is_sse = kind == "sse"
    server = SSE_SERVER if is_sse else HTTP_SERVER
    endpoint = "/sse" if is_sse else "/mcp"

    port = _free_port()
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(server),
        str(port),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await _wait_port("127.0.0.1", port)
        url = f"http://127.0.0.1:{port}{endpoint}"
        print(f"① server 已就绪: {url}")

        client_ctx = (
            McpClient.sse(url, name=kind, timeout=30.0)
            if is_sse
            else McpClient.http(url, name=kind, timeout=30.0)
        )
        async with client_ctx as client:
            tools = await client.list_tools()
            print(f"② 发现的工具: {[t.spec.name for t in tools]}")
            print(f"   目录指纹: {client.catalog.revision}")

            ok = await client.call("echo", {"text": f"hello {kind}"})
            print(f"③ echo → {ok.text!r}  is_error={ok.is_error}")

            bad = await client.call("boom", {})
            print(f"④ boom → is_error={bad.is_error}  （远端失败不抛）")

        print("⑤ 退出后 connected =", client.connected)
    finally:
        # 教程里 server 是临时拉起的；生产环境它是常驻服务，不需要这段
        proc.terminate()
        await proc.wait()


async def main() -> None:
    args = set(sys.argv[1:])
    if "--help" in args or "-h" in args:
        print(__doc__)
        return
    run_all = "--all" in args
    run_sse = "--sse" in args
    run_http = "--http" in args
    explicit_remote = run_sse or run_http
    run_stdio = run_all or not explicit_remote

    settings = Settings.from_env(log_level="WARNING")

    if run_stdio:
        print("=" * 62)
        print("① stdio 传输（子进程）")
        print("=" * 62)
        await demo_stdio(settings)

    for kind, flag, title in (
        ("sse", run_sse, "② SSE 传输（旧式，MCP 2024-11）"),
        ("http", run_http, "③ streamable-http 传输（MCP 2025-03 起推荐）"),
    ):
        if flag or run_all:
            print()
            print("=" * 62)
            print(title)
            print("=" * 62)
            await demo_remote(kind)


if __name__ == "__main__":
    asyncio.run(main())
