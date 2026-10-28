"""Agent 主循环。

驱动 plan → act → observe → reflect 的双层循环：
外层处理用户消息（初始任务 + steering / follow-up），
内层处理模型 ↔ 工具循环（一个用户消息触发多次模型调用）。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from sec.agent.context import ContextManager
from sec.agent.hooks import Block, Event, EventBus
from sec.llm.base import Completed, ModelProvider, ReasoningDelta, TextDelta
from sec.messages.content import ToolUseContent
from sec.messages.message import (
    AnyMessage,
    AssistantMessage,
    Message,
    ToolResultMessage,
)
from sec.tools.registry import ToolRegistry
from sec.tools.tool import Tool, ToolContext


async def run_loop(
    bus: EventBus,
    provider: ModelProvider,
    registry: ToolRegistry,
    system_prompt: str,
    task: str,
    max_steps: int,
    user_messages: AsyncIterator[str] | None = None,
    initial_messages: list[AnyMessage] | None = None,
    context_manager: ContextManager | None = None,
) -> list[AnyMessage]:
    """双层循环。

    外层：用户消息（初始 task + user_messages 提供的 steering / follow-up）。
    内层：模型 ↔ 工具循环（一个用户消息触发，直到模型不再调用工具）。
    initial_messages：恢复的会话历史（含 system）；None 则从 system 开始。
    context_manager：上下文管理器（可选，None 则不压缩）。
    """
    messages: list[AnyMessage] = (
        list(initial_messages) if initial_messages else [Message.system(system_prompt)]
    )
    tools = tuple(registry.specs())

    turn_prompt = task
    compacted = False  # run 内是否压缩过（决策 6 方案 A：布尔标志）

    while True:  # 外层：用户消息循环
        messages.append(Message.user(turn_prompt))

        steps = 0
        while steps < max_steps:  # 内层：模型 ↔ 工具循环
            steps += 1
            await bus.dispatch(Event.turn_start(turn=steps))

            # Context（可替换消息）
            decision = await bus.dispatch(Event.context(messages=tuple(messages)))
            if isinstance(decision, Block):
                break
            if decision is not None:
                messages = list(decision.messages)

            # 上下文压缩（context_manager 可选，三类事件 + already_compacted 追踪）
            if context_manager is not None:
                pressure = context_manager.evaluate(messages, tools, already_compacted=compacted)
                if pressure.action == "compact":
                    tokens_before = context_manager.estimate(messages, tools)
                    # before 事件（干预型：可 Block 取消）
                    decision = await bus.dispatch(
                        Event.before_compact(
                            messages=tuple(messages),
                            tokens_before=tokens_before,
                            reason=pressure.reason,
                        )
                    )
                    if not isinstance(decision, Block):
                        try:
                            result = await context_manager.compact(messages)
                            messages = result.messages
                            compacted = True
                            # after 事件（通知型：携带前后 token）
                            await bus.dispatch(
                                Event.after_compact(
                                    tokens_before=result.tokens_before,
                                    tokens_after=result.tokens_after,
                                    summary=result.summary,
                                )
                            )
                        except Exception as exc:  # noqa: BLE001 - 压缩失败不中断 run
                            # failed 事件（通知型：telemetry 配对）
                            await bus.dispatch(
                                Event.compact_failed(reason="llm_error", error_message=str(exc))
                            )
                elif pressure.action == "request_final":
                    messages = [
                        *messages,
                        Message.user("（上下文接近上限，请直接给出最终结论，不再调用工具）"),
                    ]

            # BeforeProviderRequest（可替换请求）
            decision = await bus.dispatch(
                Event.before_provider_request(messages=tuple(messages), tools=tools)
            )
            if isinstance(decision, Block):
                break
            req_messages = messages
            req_tools = tools
            if decision is not None:
                req_messages = list(decision.messages)
                req_tools = tuple(decision.tools)

            # 模型调用（流式，转发 ProviderStreamEvent）
            await bus.dispatch(Event.message_start(role="assistant"))
            assistant = None
            async for stream_event in provider.stream(req_messages, req_tools):
                if isinstance(stream_event, TextDelta):
                    await bus.dispatch(Event.provider_stream(kind="text", data=stream_event.text))
                elif isinstance(stream_event, ReasoningDelta):
                    await bus.dispatch(
                        Event.provider_stream(kind="reasoning", data=stream_event.text)
                    )
                elif isinstance(stream_event, Completed):
                    assistant = stream_event.message

            if assistant is None:
                break
            assert assistant is not None

            # MessageEnd（可替换消息）
            decision = await bus.dispatch(Event.message_end(message=assistant))
            if isinstance(decision, Block):
                break
            if decision is not None:
                assistant = decision.message

            messages.append(assistant)

            # 工具派发（read_only 并行，其余串行）
            if assistant.tool_uses:
                results = await _dispatch_tools(bus, registry, assistant)
                messages.extend(results)

            # TurnEnd（可 continue / block）
            decision = await bus.dispatch(Event.turn_end(stop_reason=assistant.stop_reason))
            if isinstance(decision, Block):
                break

            # steering：当前迭代后检查，若有则作为新用户消息继续内层
            steering = await _drain(user_messages)
            if steering is not None:
                messages.append(Message.user(steering))
                continue

            if assistant.stop_reason != "tool_use":
                break  # 内层结束（模型不再调用工具）

        # follow-up：内层结束后检查，若有则开启新的外层迭代
        follow_up = await _drain(user_messages)
        if follow_up is None:
            break  # run 结束
        turn_prompt = follow_up

    return messages


async def _drain(source: AsyncIterator[str] | None) -> str | None:
    """从消息源取一条消息；无来源或已耗尽返回 None。"""
    if source is None:
        return None
    try:
        return await source.__anext__()
    except StopAsyncIteration:
        return None


async def _dispatch_tools(
    bus: EventBus,
    registry: ToolRegistry,
    assistant: AssistantMessage,
) -> list[AnyMessage]:
    """并行 batch 执行工具调用，按原顺序回填结果。"""
    ordered_ids: list[str] = []
    blocked: dict[str, AnyMessage] = {}
    prepared: list[tuple[ToolUseContent, Tool, dict[str, Any]]] = []

    # 1. 准备阶段：派发 ToolCall（block / 替换参数）
    for tool_use in assistant.tool_uses:
        ordered_ids.append(tool_use.id)
        decision = await bus.dispatch(
            Event.tool_call(
                tool_use_id=tool_use.id,
                name=tool_use.name,
                arguments=tool_use.arguments,
            )
        )
        if isinstance(decision, Block):
            blocked[tool_use.id] = Message.tool(
                tool_use.id, f"[blocked] {decision.reason}", is_error=True
            )
            continue
        arguments = tool_use.arguments if decision is None else decision
        tool = registry.get(tool_use.name)
        if tool is None:
            blocked[tool_use.id] = Message.tool(
                tool_use.id, f"tool not found: {tool_use.name}", is_error=True
            )
            continue
        prepared.append((tool_use, tool, arguments))

    # 2. 执行阶段：read_only 并行，其余串行
    async def run_one(
        tool_use: ToolUseContent, tool: Tool, arguments: dict[str, Any]
    ) -> tuple[str, Any]:
        await bus.dispatch(
            Event.tool_execution_start(
                tool_use_id=tool_use.id,
                name=tool_use.name,
                arguments=arguments,
            )
        )
        context = ToolContext(tool_use_id=tool_use.id)
        result = await tool.run(arguments, context)
        await bus.dispatch(
            Event.tool_execution_end(tool_use_id=tool_use.id, is_error=result.is_error)
        )
        decision = await bus.dispatch(Event.tool_result(result=result))
        if decision is not None:
            result = decision
        return tool_use.id, result

    parallel_items = [x for x in prepared if x[1].annotations.read_only]
    serial_items = [x for x in prepared if not x[1].annotations.read_only]

    executed: dict[str, Any] = {}
    if parallel_items:
        pairs = await asyncio.gather(
            *[run_one(tu, tool, args) for tu, tool, args in parallel_items]
        )
        for tu_id, result in pairs:
            executed[tu_id] = result
    for tu, tool, args in serial_items:
        tu_id, result = await run_one(tu, tool, args)
        executed[tu_id] = result

    # 3. 按原顺序回填
    results: list[AnyMessage] = []
    for tu_id in ordered_ids:
        if tu_id in blocked:
            results.append(blocked[tu_id])
        else:
            results.append(ToolResultMessage(content=(executed[tu_id],)))
    return results
