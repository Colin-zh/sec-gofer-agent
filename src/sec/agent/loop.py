"""Agent 主循环。

驱动 plan → act → observe → reflect 的双层循环：
外层处理用户消息（初始任务 + steering / follow-up），
内层处理模型 ↔ 工具循环（一个用户消息触发多次模型调用）。

实时建树：每条消息 append 到 Session 树 + SessionStore 落盘（失败不丢）；
给模型时 session.history() 重建（firstKeptEntryId 跳过被摘要旧消息）。
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import AsyncIterator
from typing import Any, Protocol

from sec.agent.context import ContextManager
from sec.agent.hooks import Block, Event, EventBus
from sec.llm.base import Completed, ModelProvider, ReasoningDelta, TextDelta
from sec.messages.content import ToolUseContent
from sec.messages.message import (
    AnyMessage,
    AssistantMessage,
    EvidenceMessage,
    Message,
    ToolResultMessage,
)
from sec.session.session import Session
from sec.storage.session_store import SessionStore
from sec.tools.registry import ToolRegistry
from sec.tools.tool import Tool, ToolContext, ToolSpec


class Retriever(Protocol):
    """检索最小接口（loop 依赖协议，不直接依赖 memory 包）。"""

    async def retrieve(self, query: str, top_k: int = 5) -> Any: ...


async def run_loop(
    bus: EventBus,
    provider: ModelProvider,
    registry: ToolRegistry,
    system_prompt: str,
    task: str,
    max_steps: int,
    session: Session,
    store: SessionStore,
    user_messages: AsyncIterator[str] | None = None,
    context_manager: ContextManager | None = None,
    resume_turn: bool = False,
    memory: Retriever | None = None,
) -> list[AnyMessage]:
    """双层循环（实时建树）。

    外层：用户消息（初始 task + user_messages 提供的 steering / follow-up）。
    内层：模型 ↔ 工具循环（一个用户消息触发，直到模型不再调用工具）。
    每条消息 append 到 session 树 + store 落盘；给模型 session.history() 重建。
    """
    tools = tuple(registry.specs())
    turn_prompt = task
    compacted = False  # run 内是否压缩过（决策 6 方案 A：布尔标志）

    while True:  # 外层：用户消息循环
        if not resume_turn:
            await _append_and_persist(session, store, Message.user(turn_prompt))
        resume_turn = False  # 只跳过第一次（断点续跑：user 已在树上）

        # 检索证据（每 turn 前一次，临时上下文，不落盘）
        evidence = await _retrieve_evidence(bus, memory, turn_prompt)

        steps = 0
        while steps < max_steps:  # 内层：模型 ↔ 工具循环
            steps += 1
            await bus.dispatch(Event.turn_start(turn=steps))

            # 给模型的 context = assemble（system + 检索证据 + 历史）
            req_messages = _assemble_context(
                context_manager, system_prompt, session.history(), tools, evidence
            )

            # Context（可替换给模型的视图，不改树）
            decision = await bus.dispatch(Event.context(messages=tuple(req_messages)))
            if isinstance(decision, Block):
                break
            if decision is not None:
                req_messages = list(decision.messages)

            # 上下文压缩（树层面：summary 节点 append + firstKeptEntryId + 落盘）
            if context_manager is not None:
                pressure = context_manager.evaluate(
                    req_messages, tools, already_compacted=compacted
                )
                if pressure.action == "compact":
                    path = session.collect(stop_at_first_kept=True)
                    tokens_before = context_manager.estimate(req_messages, tools)
                    decision = await bus.dispatch(
                        Event.before_compact(
                            messages=tuple(req_messages),
                            tokens_before=tokens_before,
                            reason=pressure.reason,
                        )
                    )
                    if not isinstance(decision, Block):
                        try:
                            result = await context_manager.compact(path)
                            if result.summary is not None:
                                summary_entry = session.append_summary(
                                    result.summary, result.cut_entry_id
                                )
                                session.version = await store.append(
                                    session.id,
                                    session.version,
                                    (summary_entry,),
                                    summary_entry.id,
                                )
                                compacted = True
                                await bus.dispatch(
                                    Event.after_compact(
                                        tokens_before=result.tokens_before,
                                        tokens_after=result.tokens_after,
                                        summary=result.summary.text,
                                    )
                                )
                        except Exception as exc:  # noqa: BLE001 - 压缩失败不中断 run
                            await bus.dispatch(
                                Event.compact_failed(reason="llm_error", error_message=str(exc))
                            )
                elif pressure.action == "request_final":
                    await _append_and_persist(
                        session,
                        store,
                        Message.user("（上下文接近上限，请直接给出最终结论，不再调用工具）"),
                    )

            # 重新取给模型的 context（压缩后可能变化）
            req_messages = _assemble_context(
                context_manager, system_prompt, session.history(), tools, evidence
            )

            # BeforeProviderRequest（可替换请求）
            decision = await bus.dispatch(
                Event.before_provider_request(messages=tuple(req_messages), tools=tools)
            )
            if isinstance(decision, Block):
                break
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

            # assistant 落盘
            await _append_and_persist(session, store, assistant)

            # 工具派发（read_only 并行，其余串行），结果落盘
            if assistant.tool_uses:
                results = await _dispatch_tools(bus, registry, assistant)
                for r in results:
                    await _append_and_persist(session, store, r)

            # TurnEnd（可 continue / block）
            decision = await bus.dispatch(Event.turn_end(stop_reason=assistant.stop_reason))
            if isinstance(decision, Block):
                break

            # steering：当前迭代后检查，若有则作为新用户消息继续内层
            steering = await _drain(user_messages)
            if steering is not None:
                await _append_and_persist(session, store, Message.user(steering))
                continue

            if assistant.stop_reason != "tool_use":
                break  # 内层结束（模型不再调用工具）

        # follow-up：内层结束后检查，若有则开启新的外层迭代
        follow_up = await _drain(user_messages)
        if follow_up is None:
            break  # run 结束
        turn_prompt = follow_up

    return session.history()


def _assemble_context(
    context_manager: ContextManager | None,
    system_prompt: str,
    history: list[AnyMessage],
    tools: tuple[ToolSpec, ...],
    evidence: list[EvidenceMessage],
) -> list[AnyMessage]:
    """组装给模型的 context：system + 检索证据 + 历史（无 context_manager 时降级）。"""
    if context_manager is not None:
        return context_manager.assemble(system_prompt, history, tools, evidence)
    return [Message.system(system_prompt), *evidence, *history]


_ORIGIN_LABEL = {
    "user": "用户说的",
    "assistant": "推断",
    "tool": "工具",
}


async def _retrieve_evidence(
    bus: EventBus,
    memory: Retriever | None,
    query: str,
) -> list[EvidenceMessage]:
    """检索记忆证据：发检索轨迹事件（可观测）+ 组装 EvidenceMessage（临时，不落盘）。"""
    if memory is None:
        return []

    query_hash = hashlib.md5(query.encode()).hexdigest()[:16]
    await bus.dispatch(Event.retrieve_started(query_hash=query_hash, source="memory"))
    start = time.monotonic()
    try:
        result = await memory.retrieve(query)
        status = result.status
        ids = [h.id for h in result.semantic_memories] + [h.id for h in result.episodic_records]
        scores = [h.score for h in result.semantic_memories] + [
            h.score for h in result.episodic_records
        ]
    except Exception:  # noqa: BLE001 - 检索失败不中断 run
        result = None
        status = "failed"
        ids, scores = [], []
    latency = time.monotonic() - start
    await bus.dispatch(
        Event.retrieve_completed(
            status=status,
            result_ids=tuple(ids),
            scores=tuple(scores),
            latency=latency,
            result_count=len(ids),
            source="memory",
        )
    )
    if status != "ok" or result is None or not ids:
        return []

    lines = ["相关记忆："]
    for h in result.semantic_memories:
        src = _ORIGIN_LABEL.get(h.entry.origin, h.entry.origin)
        lines.append(f"- [{h.entry.type} | {src} | {h.entry.confidence}] {h.entry.content}")
    for h in result.episodic_records:
        src = _ORIGIN_LABEL.get(h.record.origin, h.record.origin)
        lines.append(f"- [episode | {src}] {h.record.text}")
    return [Message.evidence("\n".join(lines))]


async def _append_and_persist(
    session: Session,
    store: SessionStore,
    message: AnyMessage,
) -> None:
    """append 到 session 树（内存）+ store（落盘），更新乐观锁版本。"""
    entry = session.append(message)
    session.version = await store.append(
        session.id, session.version, (entry,), session.active_leaf_id
    )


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
