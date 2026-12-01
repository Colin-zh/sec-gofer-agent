"""示例 2：带工具的 Agent（理解工具流转）。

演示：注册工具 → 模型自主决定调用 → 工具执行 → 结果回填 → 最终回答。

运行：uv run python tutorial/demos/02_tool_agent.py
前提：.env 里配好 OPENAI_API_KEY
"""

import asyncio

from sec import Settings, ToolRegistry, run, tool


# ① 用 @tool 装饰器注册工具：
#    - 类型注解自动生成 JSON Schema（发给模型）
#    - docstring 作为工具描述（模型靠它理解用途）
#    - read_only=True 标记只读（可并行、免审批）
#    - idempotent=True 标记幂等（可安全重试）
@tool(read_only=True, idempotent=True)
def calculator(expression: str) -> str:
    """计算数学表达式，返回结果。"""
    return str(eval(expression))  # noqa: S307 - 教程演示，生产环境勿用 eval


async def main() -> None:
    settings = Settings.from_env()

    # ② 把工具登记进注册表（loop 按模型返回的工具名在这里查找）
    registry = ToolRegistry()
    registry.register(calculator)

    # ③ 执行：模型遇到计算问题时，会自主调用 calculator 工具
    result = await run(
        settings=settings,
        registry=registry,
        system_prompt="你是一个计算助手，遇到数学计算请调用 calculator 工具。",
        task="请计算 123 * 456 等于多少？",
    )

    # ④ 打印完整消息流转，看清「模型 → 工具 → 回填 → 再问」的过程
    print("===== 消息流转 =====")
    for msg in result.messages:
        role = msg.__class__.__name__.replace("Message", "")
        # assistant 纯工具调用时 text 为空，标记为「工具调用」
        text = msg.text if msg.text else "（发起工具调用）"
        print(f"[{role}] {text}")

    print(f"\n最终回答：{result.final.text if result.final else '（无）'}")


if __name__ == "__main__":
    asyncio.run(main())
