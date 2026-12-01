"""第 13 课：多 Agent（委托 vs 交接）。

跑法：uv run python tutorial/13-orchestration.py

两种控制权模型，本质相反：
- `as_tool`：父调用子 → 拿到结论 → 父继续推理
- `handoffs`：父把控制权交给子 → 父退出，子继续
"""

import asyncio

from sec import Agent, Settings
from sec.orchestration import as_tool
from sec.storage import SessionStore


async def main() -> None:
    settings = Settings.from_env(log_level="WARNING")
    store = SessionStore()  # 同一个 store，但每次 run 是独立 session

    # ═══ ① as_tool：委托并回收（父控制权不变）═══
    researcher = Agent(
        name="researcher",
        instructions="你只回答被问到的事实，一句话，不要客套。",
        read_only=True,
    )
    writer = Agent(
        name="writer",
        instructions="需要事实时调 researcher 工具，然后用一句话给出结论。",
        tools=(
            as_tool(
                researcher,
                settings=settings,
                store=store,
                description="查事实：输入问题，返回一句话答案。",
                max_turns=3,
            ),
        ),
        read_only=True,
    )

    delegated = await writer.run(
        "用 researcher 查一下：pyproject.toml 里项目的 name 是什么？",
        settings=settings,
        store=store,
    )
    print("═══ ① as_tool（父拿结果继续）═══")
    print("最终回答:", (delegated.final.text if delegated.final else "（无）")[:70])
    print("父调用的工具:", _tool_names(delegated.messages))
    print("交接记录:", delegated.handoffs, "（as_tool 没有交接）")

    # ═══ ② handoff：控制权转移（父退出）═══
    billing = Agent(
        name="billing",
        instructions="你是账单专员，只处理退款与重复扣费。一句话给结论 + 一句后续动作。",
        read_only=True,
    )
    triage = Agent(
        name="triage",
        instructions="你是分诊台。判断用户问题属于哪类，然后立刻转给对应同事，不要自己回答。",
        handoffs=(billing,),
        read_only=True,  # 交接目标也要收窄工具集，否则它会拿 bash/read 乱探索
    )

    handed_off = await triage.run(
        "我的账单被重复扣费了，要退款",
        settings=settings,
        store=store,
    )
    print("\n═══ ② handoff（控制权转移）═══")
    print("交接链:", [(h.from_agent, "→", h.to_agent) for h in handed_off.handoffs])
    print(
        "最终回答（是 billing 的）:", (handed_off.final.text if handed_off.final else "（无）")[:70]
    )
    print("消息序列:")
    for message in handed_off.messages:
        marker = ""
        if message.role == "tool_result":
            marker = "  ← 交接确认"
        elif message.role == "user" and "sec.handoff" in message.metadata:
            marker = "  ← 交接说明（带 metadata）"
        print(f"  {message.role:<12} {(message.text or '')[:26]}{marker}")


def _tool_names(messages: object) -> list[str]:
    """从消息链里取工具调用名（模型实际调了什么）。"""
    names: list[str] = []
    for message in messages:  # type: ignore[union-attr]
        if getattr(message, "role", "") == "assistant" and message.has_tool_use():
            names.extend(use.name for use in message.tool_uses)
    return names


if __name__ == "__main__":
    asyncio.run(main())
