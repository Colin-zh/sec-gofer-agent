"""第 3 课：看它怎么跑的（trace + metrics）。

跑法：uv run python tutorial/03-tracing.py
"""

from pathlib import Path

from sec import Agent, EventBus, Settings
from sec.observability import attach
from sec.storage import SessionStore
from sec.tools import tool


@tool(read_only=True)
async def scan(path: str) -> str:
    """异步工具：可以自己打 span（框架看不见的耗时）。"""
    import asyncio

    from sec.observability import span

    # target= 是我自己起的名字（**attrs 随便起），
    # 故意和工具参数 path 不同 —— 让你看清「span 的 attrs 不是工具入参」。
    async with span("read_source", target=path):
        # 异步工具里的同步 IO 要丢线程池（否则阻塞事件循环）
        text = await asyncio.to_thread(Path(path).read_text, encoding="utf-8")
    async with span("rule_scan"):
        hits = [line for line in text.splitlines() if "except:" in line]
    return f"{len(hits)} 处裸 except"


def main() -> None:
    settings = Settings.from_env(log_level="WARNING")

    # ① 挂观测：一行 = metrics + tracing
    bus = EventBus()
    attach(bus)

    agent = Agent(
        name="reviewer",
        instructions="你是审查员，先定位再回答。",
        # read / grep 是内置的（默认就在），这里只加自定义的 scan
        tools=(scan,),
        # read_only=True（默认 False）会把内置工具收窄到只读 4 个；
        # 这一课只需要读，所以显式收窄更安全。
    )

    store = SessionStore()

    result = agent.run_sync(
        "用 scan 工具看一下 src/sec/retrieval/types.py 有没有裸 except",
        settings=settings,
        store=store,
        bus=bus,
    )

    print("--- 回答 ---")
    print(result.final.text if result.final else "（无）")

    # ② 单次时间线（谁的耗时最长、工具传了什么参数）
    print("\n--- trace 树 ---")
    print(bus.tracing.render_tree())

    # ③ 跨 run 聚合指标
    print("--- 指标 ---")
    print(bus.metrics.render_text())


if __name__ == "__main__":
    main()
