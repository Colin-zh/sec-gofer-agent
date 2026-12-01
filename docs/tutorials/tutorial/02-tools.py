"""第 2 课：给它装工具。

跑法：uv run python tutorial/02-tools.py
"""

from pathlib import Path

from sec import Agent, Settings
from sec.storage import SessionStore
from sec.tools import tool


# ---------- ① 自定义工具：普通函数 + 一行装饰器 ----------
@tool(read_only=True)
def count_lines(path: str) -> str:
    """统计文件的行数。"""
    return str(sum(1 for _ in Path(path).open(encoding="utf-8")))


def main() -> None:
    settings = Settings.from_env(log_level="WARNING")

    agent = Agent(
        name="inspector",
        instructions="你是代码检查助手。需要看文件时调用工具，最后用一句话汇报。",
        # read / ls / grep / find 是内置的（默认就在），这里只加自定义工具
        tools=(count_lines,),
    )

    store = SessionStore()

    result = agent.run_sync(
        "pyproject.toml 有多少行？用 count_lines 工具查。",
        settings=settings,
        store=store,
    )
    print(result.final.text if result.final else "（模型没返回内容）")

    # 看模型到底调了什么
    print("\n--- 消息链 ---")
    for message in result.messages:
        if message.role == "assistant" and message.has_tool_use():
            for use in message.tool_uses:
                print(f"  调工具 {use.name}({use.arguments})")
        elif message.role == "tool_result":
            # ToolResultMessage.content 是内容块元组，第一个通常是 ToolResultContent
            block = message.content[0]
            text = getattr(block, "content", "")
            print(f"  结果   {text[:40]}")
        else:
            print(f"  {message.role:<8} {(message.text or '')[:40]}")


if __name__ == "__main__":
    main()
