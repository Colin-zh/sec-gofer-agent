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
from dataclasses import replace
from typing import Any

from sec.cognition.api import Cognition
from sec.cognition.procedural import Procedural, ProceduralContext, ProceduralStore
from sec.llm.base import Completed, ModelProvider, ReasoningDelta, TextDelta
from sec.messages.content import ToolUseContent
from sec.messages.message import (
    AnyMessage,
    AssistantMessage,
    EvidenceMessage,
    Message,
    ToolResultMessage,
)
from sec.runtime.context import ContextManager
from sec.runtime.hooks import Block, Event, EventBus, bind_current_tool
from sec.session.session import Session
from sec.storage.session_store import SessionStore
from sec.tools.registry import ToolRegistry
from sec.tools.tool import Tool, ToolContext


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
    cognition: Cognition | None = None,
    procedural: Procedural | ProceduralStore | None = None,
    procedural_context: ProceduralContext | None = None,
    user_id: str = "local",
    corpora: tuple[str, ...] | None = None,
    cancel: Any = None,
) -> list[AnyMessage]:
    """双层循环（实时建树）。

    外层：用户消息（初始 task + user_messages 提供的 steering / follow-up）。
    内层：模型 ↔ 工具循环（一个用户消息触发，直到模型不再调用工具）。
    每条消息 append 到 session 树 + store 落盘；给模型 session.history() 重建。
    """
    tools = tuple(registry.specs())
    assembler = context_manager if context_manager is not None else ContextManager()
    if procedural_context is not None and procedural is None:
        raise ValueError("procedural_context requires a Procedural instance")
    turn_prompt = task
    turn = 0
    compacted = False  # run 内是否压缩过（决策 6 方案 A：布尔标志）

    def _cancelled() -> bool:
        return cancel is not None and cancel.is_set()

    while True:  # 外层：用户消息循环
        if resume_turn:
            start_entry = session.pending_turn_start()
            if start_entry is None:
                raise ValueError("cannot resume without a pending turn start")
        else:
            start_entry = session.start_turn(turn_prompt)
            if procedural_context is not None:
                origin = {
                    "user_id": procedural_context.user_id,
                    "workspace": (
                        str(procedural_context.workspace.resolve())
                        if procedural_context.workspace is not None
                        else None
                    ),
                    "related_paths": [str(p) for p in procedural_context.related_paths],
                }
                start_entry = replace(
                    start_entry,
                    message=replace(
                        start_entry.message,
                        metadata={**start_entry.message.metadata, "sec.procedural_origin": origin},
                    ),
                )
                session.entries[start_entry.id] = start_entry
            session.version = await store.append(
                session.id, session.version, (start_entry,), start_entry.id
            )
        resume_turn = False  # 只跳过第一次（断点续跑：user 已在树上）

        turn += 1
        await bus.dispatch(Event.turn_start(turn=turn))

        snapshot = None
        resolved_procedural = procedural or (
            cognition.procedural if cognition is not None else None
        )
        if resolved_procedural is not None:
            snapshot = await resolved_procedural.load(procedural_context or ProceduralContext())

        # 检索证据（每 turn 前一次，临时上下文，不落盘）
        evidence = await _retrieve_evidence(
            bus,
            cognition,
            turn_prompt,
            (user_id,),
            corpora,
            context=tuple(session.history()[-_GATE_CONTEXT_MESSAGES:]),
        )

        steps = 0
        end_reason = "max_steps"
        assistant = None
        while steps < max_steps:  # 内层：模型 ↔ 工具循环
            if _cancelled():
                end_reason = "cancelled"
                break
            steps += 1

            # 给模型的 context = assemble（system + 检索证据 + 历史）
            req_messages = assembler.assemble(
                system_prompt, session.history(), tools, evidence, procedural=snapshot
            )

            # Context（可替换给模型的视图，不改树）
            decision = await bus.dispatch(Event.context(messages=tuple(req_messages)))
            if isinstance(decision, Block):
                end_reason = "blocked"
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
            req_messages = assembler.assemble(
                system_prompt, session.history(), tools, evidence, procedural=snapshot
            )

            # BeforeProviderRequest（可替换请求）
            decision = await bus.dispatch(
                Event.before_provider_request(messages=tuple(req_messages), tools=tools)
            )
            if isinstance(decision, Block):
                end_reason = "blocked"
                break
            req_tools = tools
            if decision is not None:
                req_messages = list(decision.messages)
                req_tools = tuple(decision.tools)

            # 模型调用（流式，转发 ProviderStreamEvent）
            await bus.dispatch(Event.message_start(role="assistant"))
            assistant = None
            stream_start = time.monotonic()  # TTFT/TTFR 起点（单调时钟）
            ttft_ms: float | None = None
            ttfr_ms: float | None = None
            async for stream_event in provider.stream(req_messages, req_tools):
                if isinstance(stream_event, TextDelta):
                    if ttft_ms is None:
                        ttft_ms = (time.monotonic() - stream_start) * 1000
                    await bus.dispatch(Event.provider_stream(kind="text", data=stream_event.text))
                elif isinstance(stream_event, ReasoningDelta):
                    if ttfr_ms is None:
                        ttfr_ms = (time.monotonic() - stream_start) * 1000
                    await bus.dispatch(
                        Event.provider_stream(kind="reasoning", data=stream_event.text)
                    )
                elif isinstance(stream_event, Completed):
                    assistant = stream_event.message

            if assistant is None:
                end_reason = "no_response"
                break
            assert assistant is not None

            # TTFT/TTFR 写入消息 metadata（落盘可回放）
            if ttft_ms is not None or ttfr_ms is not None:
                latency_meta: dict[str, Any] = {}
                if ttft_ms is not None:
                    latency_meta["ttft_ms"] = round(ttft_ms, 1)
                if ttfr_ms is not None:
                    latency_meta["ttfr_ms"] = round(ttfr_ms, 1)
                assistant = replace(assistant, metadata={**assistant.metadata, **latency_meta})

            # MessageEnd（可替换消息；Block 区分 reject 重试 / refrain 停止）
            decision = await bus.dispatch(
                Event.message_end(message=assistant, ttft_ms=ttft_ms, ttfr_ms=ttfr_ms)
            )
            if isinstance(decision, Block):
                if decision.refrain:
                    end_reason = "refrained"
                    break  # 禁止继续：停止整个 run
                # reject：反馈失败原因，模型重试（max_steps 限次）
                await _append_and_persist(
                    session, store, Message.user(f"[校验失败] {decision.reason}，请重新生成")
                )
                continue
            if decision is not None:
                assistant = decision.message

            # assistant 落盘
            await _append_and_persist(session, store, assistant)

            # 工具派发（read_only 并行，其余串行），结果落盘
            if assistant.tool_uses:
                if _cancelled():
                    # 中断：为每个未完成的 tool_use 补一条 cancelled 结果
                    # （否则 session 树上 assistant.tool_calls 无对应 tool 消息，
                    #   下次请求 provider 会 400）
                    for tool_use in assistant.tool_uses:
                        cancelled_result = Message.tool(tool_use.id, "cancelled", is_error=True)
                        await _append_and_persist(session, store, cancelled_result)
                        await bus.dispatch(
                            Event.tool_execution_end(
                                tool_use_id=tool_use.id,
                                is_error=True,
                                name=tool_use.name,
                                result_preview="cancelled",
                            )
                        )
                    end_reason = "cancelled"
                    break
                try:
                    results = await _dispatch_tools(bus, registry, assistant, cancel)
                except asyncio.CancelledError:
                    # 强制中断（task.cancel）：工具结果丢失，必须补 cancelled 结果
                    # 否则 session 树上 tool_calls 无对应 tool 消息 → 下次请求 400
                    for tool_use in assistant.tool_uses:
                        await _append_and_persist(
                            session,
                            store,
                            Message.tool(tool_use.id, "cancelled", is_error=True),
                        )
                        await bus.dispatch(
                            Event.tool_execution_end(
                                tool_use_id=tool_use.id,
                                is_error=True,
                                name=tool_use.name,
                                result_preview="cancelled",
                            )
                        )
                    raise
                for r in results:
                    await _append_and_persist(session, store, r)

            # steering：当前迭代后检查，若有则作为新用户消息继续内层
            steering = await _drain(user_messages)
            if steering is not None:
                await _append_and_persist(session, store, Message.user(steering))
                continue

            if assistant.stop_reason != "tool_use":
                end_reason = assistant.stop_reason
                break  # 内层结束（模型不再调用工具）

        # 外层 turn 收尾；工具步骤和 steering 不单独派发。
        if end_reason == "stop" and assistant is not None and not assistant.tool_uses:
            end_entry = session.turn_end_entry(start_entry.id)
            session.version = await store.update_metadata(
                session.id, session.version, end_entry.id, end_entry.message.metadata
            )
            session.entries[end_entry.id] = end_entry
        await bus.dispatch(Event.turn_end(stop_reason=end_reason))

        # refrain：禁止继续，立即结束 run（不等 follow-up）
        if end_reason == "refrained":
            break

        # follow-up：内层结束后检查，若有则开启新的外层迭代
        follow_up = await _drain(user_messages)
        if follow_up is None:
            break  # run 结束
        turn_prompt = follow_up

    return session.history()


# 传给记忆门控的对话条数（含当前输入）。够判断「上文是否已够答」，又不至于推高
# 每个 turn 的门控成本（门控是一次额外的 LLM 调用）。
_GATE_CONTEXT_MESSAGES = 6

_SOURCE_LABEL = {
    "user": "用户说的",
    "assistant": "推断",
    "tool": "工具",
}


async def _retrieve_evidence(
    bus: EventBus,
    cognition: Cognition | None,
    query: str,
    scopes: tuple[str, ...],
    corpora: tuple[str, ...] | None = None,
    context: tuple[AnyMessage, ...] = (),
) -> list[EvidenceMessage]:
    """检索记忆证据：发检索轨迹事件（可观测）+ 组装 EvidenceMessage（临时，不落盘）。

    `scopes` 必填——多租户下「不传」等价查所有用户，`Memory.retrieve` 已强制非空。

    `context` 交给门控判断「现有对话是否已经够答」——只看孤零零一句时，
    「数据库用什么」这种无主语短语很容易被误判成「不需要查」。
    """
    # `can_retrieve=False`（纯技能 Cognition）时直接跳过：不发空事件、不查库
    if cognition is None or not cognition.can_retrieve:
        return []

    query_hash = hashlib.md5(query.encode()).hexdigest()[:16]
    await bus.dispatch(Event.retrieve_started(query_hash=query_hash, source="memory"))
    start = time.monotonic()
    try:
        result = await cognition.retrieve(query, scopes=scopes, corpora=corpora, context=context)
        status = result.status
        all_refs = [*result.knowledge, *result.refs]
        ids = (
            [h.id for h in result.semantic_memories]
            + [h.id for h in result.episodic_records]
            + [r.source_id for r in result.knowledge]
        )
        scores = (
            [h.score for h in result.semantic_memories]
            + [h.score for h in result.episodic_records]
            + [r.score for r in result.knowledge]
        )
        del all_refs  # 只用于说明 refs 已含 knowledge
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
            scopes=scopes,
        )
    )
    if status != "ok" or result is None or not ids:
        return []

    return [Message.evidence(_render_evidence(result))]


def _render_evidence(bundle: Any) -> str:
    """按来源分组渲染证据：知识库（权威）在前，记忆/历史在后。

    分组的意义：**不把用户偏好伪装成权威知识**（见 `记忆总览.md` 决策 2）。
    """
    parts: list[str] = []

    if bundle.knowledge:
        lines = ["[知识库]"]
        for ref in bundle.knowledge:
            meta = [m for m in (ref.source_version, ref.locator) if m]
            suffix = f"（{'，'.join(meta)}）" if meta else ""
            lines.append(f"- {ref.content}{suffix}")
        parts.append("\n".join(lines))

    if bundle.semantic_memories:
        lines = ["[相关记忆]"]
        for h in bundle.semantic_memories:
            src = _SOURCE_LABEL.get(h.entry.source, h.entry.source)
            lines.append(f"- [{h.entry.type} | {src} | {h.entry.confidence}] {h.entry.content}")
        parts.append("\n".join(lines))

    if bundle.episodic_records:
        lines = ["[历史片段]"]
        for h in bundle.episodic_records:
            src = _SOURCE_LABEL.get(h.record.source, h.record.source)
            lines.append(f"- [episode | {src}] {h.record.text}")
        parts.append("\n".join(lines))

    return "\n\n".join(parts)


async def _append_and_persist(
    session: Session,
    store: SessionStore,
    message: AnyMessage,
) -> None:
    """append 到 session 树（内存）+ store（落盘），更新乐观锁版本。"""
    if "sec.turn" in message.metadata:
        raise ValueError("sec.turn metadata is reserved for framework turn boundaries")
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
    cancel: Any = None,
) -> list[AnyMessage]:
    """并行 batch 执行工具调用，按原顺序回填结果。"""
    ordered_ids: list[str] = []
    blocked: dict[str, AnyMessage] = {}
    prepared: list[tuple[ToolUseContent, Tool, dict[str, Any]]] = []

    # 1. 准备阶段：派发 ToolCall（block / 替换参数）
    for tool_use in assistant.tool_uses:
        ordered_ids.append(tool_use.id)
        tool = registry.get(tool_use.name)
        decision = await bus.dispatch(
            Event.tool_call(
                tool_use_id=tool_use.id,
                name=tool_use.name,
                arguments=tool_use.arguments,
                annotations=tool.annotations if tool else None,
            )
        )
        if isinstance(decision, Block):
            blocked[tool_use.id] = Message.tool(
                tool_use.id, f"[blocked] {decision.reason}", is_error=True
            )
            continue
        arguments = tool_use.arguments if decision is None else decision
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
        context = ToolContext(tool_use_id=tool_use.id, cancel=cancel, bus=bus)
        with bind_current_tool(tool_use.id):
            result = await tool.run(arguments, context)
        await bus.dispatch(
            Event.tool_execution_end(
                tool_use_id=tool_use.id,
                is_error=result.is_error,
                name=tool_use.name,
                result_preview=(result.content or "")[:300],
            )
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
