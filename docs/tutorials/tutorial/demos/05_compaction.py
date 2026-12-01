"""示例 5：上下文压缩（超阈值自动摘要）。

演示：开启 context_compression → 消息超阈值 → 自动摘要旧消息 → 订阅事件观察压缩。

运行：uv run python tutorial/demos/05_compaction.py
前提：.env 里配好 OPENAI_API_KEY
"""

import asyncio

from sec import Event, EventBus, Settings, ToolRegistry, run


async def main() -> None:
    # ① 开启压缩，设小窗口便于观察触发
    settings = Settings.from_env(
        context_compression=True,
        context_window_tokens=8000,  # 小窗口：长输入容易超阈值
        keep_recent_tokens=2000,  # 压缩时保留最近 2000 token
    )
    registry = ToolRegistry()

    # ② 订阅压缩事件：观察压缩前后 token 变化
    bus = EventBus()

    @bus.on(Event.SESSION_AFTER_COMPACT)
    def on_compact(event, ctx):  # noqa: ANN001 - 事件 handler 签名 (event, ctx)
        print(f"[压缩] {event.tokens_before} → {event.tokens_after} tokens")

    # ③ 超长 system prompt：撑大上下文，触发自动压缩
    long_context = "背景资料：" + "这是很长的上下文内容需要被压缩。" * 800

    result = await run(
        settings=settings,
        registry=registry,
        system_prompt=long_context,
        task="请总结背景资料的关键信息。",
        bus=bus,
    )

    print(f"\n最终回答：{result.final.text if result.final else '（无）'}")


if __name__ == "__main__":
    asyncio.run(main())
