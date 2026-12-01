"""示例 11：四种 multi-agent 模式（全部用假 provider，**不需要 API key**）。

| 模式 | 连接性质 | 谁提供原语 |
| --- | --- | --- |
| ① 协调者—专家 | 语义（父知道专家的能力） | SDK：`as_tool` |
| ② 交接 | 语义（共享 session，换 owner） | SDK：`handoffs` |
| ③ 流水线 | 调度（agent 互相不知道） | **调用方代码**（`chain`） |
| ④ 并行 | 调度（互相不知道） | **调用方代码**（`fan_out`） |

运行：`uv run python tutorial/demos/11_multi_agent_patterns.py`

判据见 `docs/notes/SecGoferAgent/orchestration/编排总览.md`：
**需要「互相知道对方存在」的才是 SDK 的职责。**
"""

import asyncio
from collections.abc import AsyncIterator, Sequence
from typing import Any

from sec import Agent, SessionStore, Settings, run
from sec.llm.base import Completed, ModelRequestOptions, StreamEvent
from sec.messages.content import ToolUseContent
from sec.messages.message import AnyMessage, AssistantMessage, Message
from sec.orchestration import as_tool
from sec.tools.tool import ToolSpec

SETTINGS = Settings(openai_api_key="dummy", storage_backend="in_memory")


class FakeProvider:
    """按「最后一个 user 消息里有哪个关键词」返回预设回答。

    够用来演示编排结构；不模拟真实推理。
    """

    def __init__(self, rules: Sequence[tuple[str, str]]) -> None:
        self._rules = tuple(rules)
        self.calls = 0

    async def complete(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
        *,
        on_call: Any = None,
    ) -> AssistantMessage:
        raise NotImplementedError("本示例只用 stream")

    async def stream(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
        *,
        on_call: Any = None,
    ) -> AsyncIterator[StreamEvent]:
        self.calls += 1
        # 只看**最后一条 user 消息**：流水线里它就是上一段的输出
        last_user = next(
            (
                getattr(m, "text", "") or ""
                for m in reversed(messages)
                if getattr(m, "role", "") == "user"
            ),
            "",
        )
        for needle, answer in self._rules:
            if needle in last_user:
                yield Completed(Message.assistant(answer))
                return
        yield Completed(Message.assistant("（无匹配规则）"))

    async def aclose(self) -> None:
        return None


# ── ③ 流水线（SDK 不提供，这是参考实现）──────────────────


async def chain(
    task: str,
    agents: list[Agent],
    *,
    provider: Any = None,
    store: SessionStore | None = None,
) -> str:
    """顺序执行；每段**独立 session**，输出即下一段输入。

    **三个必须自己决定的点**（这就是它不该是 SDK API 的原因）：

    1. 中间结果是文本还是结构化 → 这里用 `result.final.text`
    2. 每段独立 session 还是共享 → 这里独立（`Agent.run` 默认新建）
    3. 某段没给出结论怎么办 → 这里抛错（不静默用上一段）
    """
    text = task
    for stage, agent in enumerate(agents):
        result = await agent.run(text, settings=SETTINGS, provider=provider, store=store)
        if result.final is None:
            raise RuntimeError(f"stage {stage} ({agent.name}) 没有给出结论")
        print(f"   stage {stage} [{agent.name}] → {result.final.text[:40]}")
        text = result.final.text
    return text


# ── ④ 并行（SDK 不提供，这是参考实现）────────────────────


async def fan_out(
    task: str,
    agents: dict[str, Agent],
    *,
    limit: int = 3,
    provider: Any = None,
    store: SessionStore | None = None,
) -> dict[str, str | Exception]:
    """并行跑多个 agent（各自独立 session），返回 `{名字: 结果或异常}`。

    堵住 `asyncio.gather` 的三个坑：单点失败、并发上限、结果约定。
    """
    sem = asyncio.Semaphore(limit)

    async def _one(name: str, agent: Agent) -> tuple[str, str | Exception]:
        async with sem:
            try:
                result = await agent.run(task, settings=SETTINGS, provider=provider, store=store)
                return name, result.final.text if result.final else ""
            except Exception as exc:  # noqa: BLE001 — 单点失败不影响其他
                return name, exc

    return dict(await asyncio.gather(*(_one(n, a) for n, a in agents.items())))


# ── 四种模式 ────────────────────────────────────────────


async def demo_supervisor() -> None:
    """① 协调者—专家：专家变工具，父拿结果汇总。"""
    print("① 协调者—专家（as_tool）")

    researcher = Agent(name="researcher", instructions="查资料。", read_only=True)

    # 假模型的规则：看到「请汇总」就给最终答案；否则调专家
    class SupervisorProvider(FakeProvider):
        def __init__(self) -> None:
            super().__init__((("查资料", "资料：市场年增 20%"), ("做分析", "分析：需求在增长")))
            self.seen_tools = False

        async def stream(
            self,
            messages: Sequence[AnyMessage],
            tools: Sequence[ToolSpec] = (),
            options: ModelRequestOptions | None = None,
            *,
            on_call: Any = None,
        ) -> AsyncIterator[StreamEvent]:
            has_tool_result = any(getattr(m, "role", "") == "tool_result" for m in messages)
            if has_tool_result:
                yield Completed(Message.assistant("汇总：市场在涨，值得进入。"))
                return
            yield Completed(
                Message.assistant(
                    "先问专家",
                    tool_uses=(
                        ToolUseContent(id="t1", name="researcher", arguments={"task": "查资料"}),
                    ),
                    stop_reason="tool_use",
                )
            )

    supervisor = Agent(
        name="supervisor",
        instructions="分派任务给专家，最后汇总",
        tools=(
            as_tool(
                researcher, settings=SETTINGS, provider=FakeProvider((("查资料", "资料：涨"),))
            ),
        ),
    )
    result = await supervisor.run("评估市场", settings=SETTINGS, provider=SupervisorProvider())
    print(f"   最终回答（父的）: {result.final.text if result.final else None}\n")


async def demo_handoff() -> None:
    """② 交接：控制权转移，最终回答是子 Agent 的。"""
    print("② 交接（handoffs）")

    refund = Agent(name="refund", instructions="处理退款。", read_only=True)
    reception = Agent(
        name="reception",
        instructions="接待；需要退款时移交",
        handoffs=(refund,),
        read_only=True,
    )

    class TriageProvider(FakeProvider):
        def __init__(self) -> None:
            super().__init__((("处理退款", "退款已受理"),))

        async def stream(
            self,
            messages: Sequence[AnyMessage],
            tools: Sequence[ToolSpec] = (),
            options: ModelRequestOptions | None = None,
            *,
            on_call: Any = None,
        ) -> AsyncIterator[StreamEvent]:
            has_tool_result = any(getattr(m, "role", "") == "tool_result" for m in messages)
            if has_tool_result:
                yield Completed(Message.assistant("退款已受理，3 个工作日到账。"))
                return
            yield Completed(
                Message.assistant(
                    "转给退款专员",
                    tool_uses=(
                        ToolUseContent(
                            id="t1", name="transfer_to_refund", arguments={"task": "处理退款"}
                        ),
                    ),
                    stop_reason="tool_use",
                )
            )

    result = await run(
        SETTINGS,
        reception.registry(),
        reception.instructions,
        "我要退款",
        provider=TriageProvider(),
        store=SessionStore("in_memory"),
    )
    print(f"   最终回答（子的）: {result.final.text if result.final else None}")
    print(f"   交接链: {[(h.from_agent, '→', h.to_agent) for h in result.handoffs]}\n")


async def demo_pipeline() -> None:
    """③ 流水线：应用层顺序 + 显式传结果。"""
    print("③ 流水线（调用方代码）")
    retriever = Agent(name="retriever", instructions="检索。", read_only=True)
    analyst = Agent(name="analyst", instructions="分析。", read_only=True)
    writer = Agent(name="writer", instructions="写作。", read_only=True)

    # 规则「具体在前」：宽泛的「财报」必须放最后，否则会抢先命中
    provider = FakeProvider(
        (
            ("找到 3 份财报", "营收年增 18%，毛利率持平"),
            ("营收年增", "报告：公司基本面稳健"),
            ("财报", "找到 3 份财报"),
        )
    )
    report = await chain("分析财报", [retriever, analyst, writer], provider=provider)
    print(f"   最终输出: {report}\n")


async def demo_parallel() -> None:
    """④ 并行：应用层并发 + 单点失败隔离。"""
    print("④ 并行（调用方代码）")
    agents = {
        "market": Agent(name="market", instructions="市场视角。", read_only=True),
        "tech": Agent(name="tech", instructions="技术视角。", read_only=True),
        "risk": Agent(name="risk", instructions="风险视角。", read_only=True),
    }

    # 每个 agent 看到相同的 task，所以要靠 provider 区分——这里用同一个假 provider
    provider = FakeProvider((("评估", "该维度结论：可行"),))
    views = await fan_out("评估进入欧洲市场", agents, limit=2, provider=provider)
    for name, outcome in views.items():
        if isinstance(outcome, Exception):
            print(f"   {name}: ❌ {type(outcome).__name__}")
        else:
            print(f"   {name}: {outcome}")

    # 演示单点失败不拖垮其他
    class FailOnRisk(FakeProvider):
        async def stream(
            self,
            messages: Sequence[AnyMessage],
            tools: Sequence[ToolSpec] = (),
            options: ModelRequestOptions | None = None,
            *,
            on_call: Any = None,
        ) -> AsyncIterator[StreamEvent]:
            text = " ".join(getattr(m, "text", "") or "" for m in messages)
            if "风险视角" in text:
                raise RuntimeError("风险 agent 挂了")
            yield Completed(Message.assistant("该维度结论：可行"))

    risky = await fan_out("评估进入欧洲市场", agents, provider=FailOnRisk(()))
    print(
        "   单点失败隔离:",
        {k: type(v).__name__ if isinstance(v, Exception) else "ok" for k, v in risky.items()},
    )


async def main() -> None:
    await demo_supervisor()
    await demo_handoff()
    await demo_pipeline()
    await demo_parallel()
    print("\n结论：①② 需要 SDK（要动 loop）；③④ 是调度，调用方 15 行就够。")


if __name__ == "__main__":
    asyncio.run(main())
