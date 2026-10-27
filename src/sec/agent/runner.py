"""运行编排器。

组装 provider / registry / system prompt，派发 run 级事件，执行 loop，收尾返回。
provider 默认从 Settings 构造，重试在 provider 层（SDK max_retries）。
"""

from __future__ import annotations

from dataclasses import dataclass

from sec.agent.hooks import Block, Event, EventBus
from sec.agent.loop import run_loop
from sec.config.settings import Settings
from sec.llm.base import ModelProvider
from sec.messages.message import AnyMessage, AssistantMessage
from sec.tools.registry import ToolRegistry


@dataclass(frozen=True, slots=True)
class RunResult:
    """一次运行的最终结果。"""

    messages: list[AnyMessage]
    final: AssistantMessage | None = None


async def run(
    settings: Settings,
    registry: ToolRegistry,
    system_prompt: str,
    task: str,
    max_steps: int | None = None,
    bus: EventBus | None = None,
    provider: ModelProvider | None = None,
) -> RunResult:
    """组装并执行一次完整运行。

    provider 缺省时从 settings 构造 OpenAIProvider；显式传入用于测试/多模型。
    """
    bus = bus or EventBus()
    provider = provider or _build_provider(settings)
    actual_max_steps = max_steps if max_steps is not None else settings.max_steps

    # Input（可替换输入）
    decision = await bus.dispatch(Event.input(text=task))
    if isinstance(decision, Block):
        return RunResult(messages=[])
    if decision is not None:
        task = decision.text

    # BeforeAgentStart（可替换 prompt；tools 替换后置）
    decision = await bus.dispatch(
        Event.before_agent_start(
            system_prompt=system_prompt,
            tools=tuple(registry.specs()),
        )
    )
    if isinstance(decision, Block):
        return RunResult(messages=[])
    if decision is not None:
        system_prompt = decision.system_prompt

    await bus.dispatch(Event.agent_start())

    messages = await run_loop(bus, provider, registry, system_prompt, task, actual_max_steps)

    await bus.dispatch(Event.agent_before_settle())
    await bus.dispatch(Event.agent_end())

    final = None
    for m in reversed(messages):
        if isinstance(m, AssistantMessage):
            final = m
            break

    return RunResult(messages=messages, final=final)


def _build_provider(settings: Settings) -> ModelProvider:
    """按 settings.provider 分派，构造对应 Provider。"""
    if settings.provider == "openai":
        from sec.llm.openai_provider import OpenAIProvider

        return OpenAIProvider(
            api_key=settings.openai_api_key or "",
            model=settings.openai_model,
            base_url=settings.openai_base_url,
            timeout=settings.timeout,
            max_output_tokens=settings.max_output_tokens,
            max_retries=settings.max_retries,
        )
    if settings.provider == "anthropic":
        raise NotImplementedError("anthropic provider is not implemented yet (P2)")
    raise ValueError(f"unsupported provider: {settings.provider!r}")
