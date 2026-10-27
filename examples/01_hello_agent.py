"""示例 1：最简单的 Agent（认识闭环）。

跑通最小闭环：加载配置 → 组装（空）工具 → 执行 run → 拿到最终回答。

运行：uv run python examples/01_hello_agent.py
前提：.env 里配好 OPENAI_API_KEY（参考 .env.example）
"""

import asyncio

from sec import Settings, ToolRegistry, run


async def main() -> None:
    # ① 加载配置：从 .env / 环境变量读取 API key、模型名（密钥不落代码）
    settings = Settings.from_env()

    # ② 空的工具注册表：本示例不注册工具，纯对话
    registry = ToolRegistry()

    # ③ 执行一次完整运行：
    #    run 内部会走「模型 → （无工具）→ 最终回答」的闭环
    result = await run(
        settings=settings,
        registry=registry,
        system_prompt="你是一个友好的助手。",
        task="用一句话介绍你自己",
    )

    # ④ 拿到最终回答（result.final 是最后一条 assistant 消息）
    print(f"最终回答：{result.final.text if result.final else '（无）'}")
    print(f"消息总数：{len(result.messages)}（system + user + assistant）")


if __name__ == "__main__":
    asyncio.run(main())
