"""示例 3：Hook 用法（理解事件系统）。

演示两类 hook：
- 观察型：订阅事件，打印日志（只看不改）
- 干预型：订阅事件，返回 Block 拦截（能拦/改/停）

运行：uv run python tutorial/demos/03_hooks_demo.py
前提：.env 里配好 OPENAI_API_KEY

提示：把 BLOCK_TOOL 改成 True，观察「查天气」工具被拦截后，模型无法回答——
这才是 Block 的直观效果（工具是模型唯一获取天气的途径）。
"""

import asyncio

from sec import Block, Event, EventBus, Settings, ToolRegistry, run, tool

# 拦截开关：改成 True，「查天气」工具就会被拦截，模型只能承认无法查询
BLOCK_TOOL = False


@tool(read_only=True, idempotent=True)
def get_weather(city: str) -> str:
    """查询指定城市的天气（模拟，返回固定数据）。"""
    return f"{city} 晴，25°C"


async def main() -> None:
    settings = Settings.from_env()
    registry = ToolRegistry()
    registry.register(get_weather)

    # ① 创建事件总线
    bus = EventBus()

    # ② 观察型 hook：工具调用前/后打印日志（handler 返回 None = 不干预）
    @bus.on(Event.TOOL_CALL)
    def log_tool_call(event, ctx):
        print(f"[观察] 即将调用工具: {event.name}({event.arguments})")

    @bus.on(Event.TOOL_RESULT)
    def log_tool_result(event, ctx):
        print(f"[观察] 工具结果: {event.result.content}")

    # ③ 干预型 hook：返回 Block 拦截工具调用
    #    多个 handler 按订阅顺序执行，Block 会短路（后续 handler 不再执行）
    @bus.on(Event.TOOL_CALL)
    def approve(event, ctx):
        if BLOCK_TOOL and event.name == "get_weather":
            return Block(reason="get_weather 被拦截（BLOCK_TOOL=True）")

    # ④ 执行（传入事件总线）
    result = await run(
        settings=settings,
        registry=registry,
        system_prompt="你是一个天气助手，查天气请调用 get_weather 工具。",
        task="北京今天天气怎么样？",
        bus=bus,
    )

    print(f"\n最终回答：{result.final.text if result.final else '（无最终回答）'}")
    if BLOCK_TOOL:
        print("（工具被拦截，模型无法自己查天气——这正是 Block 的效果）")


if __name__ == "__main__":
    asyncio.run(main())
