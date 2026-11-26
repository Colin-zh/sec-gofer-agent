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
from dataclasses import dataclass, replace
from typing import Any

from sec.cognition.api import Cognition
from sec.cognition.procedural import Procedural, ProceduralContext, ProceduralStore
from sec.llm.base import Completed, ModelProvider, ReasoningDelta, TextDelta
from sec.messages.message import (
    AnyMessage,
    AssistantMessage,
    EvidenceMessage,
    Message,
    UserMessage,
)
from sec.runtime.context import ContextManager
from sec.runtime.dispatch import dispatch_tools
from sec.runtime.hooks import Block, Event, EventBus, RetrievedHit
from sec.runtime.signals import HandoffRequest
from sec.session.session import Session
from sec.storage.session_store import SessionStore
from sec.tools.registry import ToolRegistry


@dataclass(frozen=True, slots=True)
class LoopResult:
    """`run_loop` 的结果：消息历史 + 可能的交接请求。

    为什么不用异常传交接：异常会跳过 loop 的收尾（session 状态、补 `tool_result`），
    而「补 `tool_result`」是硬要求——否则 session 树上 `assistant.tool_calls`
    没有对应的 `tool` 消息，下一次请求 provider 直接 400。
    """

    messages: list[AnyMessage]
    handoff: HandoffRequest | None = None
    steps_used: int = 0
    turns_used: int = 0
    end_reason: str = ""
    """这一轮怎么结束的：`stop` / `max_steps` / `blocked` / `refrained` /
    `cancelled` / `waiting_input` / `handoff` / `no_response`。

    **必须传出去**：`max_steps` 时模型还没给出最终回答，前端不提示的话
    用户只看到「突然不说话了」（实测）。"""
    """本次 run_loop 内层循环用掉的步数（跨 turn 累加）——交接编排扣减全局预算用。"""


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
    follow_ups: AsyncIterator[str] | None = None,
    context_manager: ContextManager | None = None,
    user_message_appended: bool = False,
    agent: str = "",
    start_turn: int = 1,
    cognition: Cognition | None = None,
    procedural: Procedural | ProceduralStore | None = None,
    procedural_context: ProceduralContext | None = None,
    user_id: str = "local",
    corpora: tuple[str, ...] | None = None,
    cancel: Any = None,
) -> LoopResult:
    """双层循环（实时建树）。

    外层：用户消息（初始 task + `follow_ups`）。
    内层：模型 ↔ 工具循环（一个用户消息触发，直到模型不再调用工具）。

    两条**独立**消息通道，对应 UI 的两种「再发一条」：

    | 参数 | 语义 | 检查点 |
    | --- | --- | --- |
    | `user_messages` | **steering**：当前 turn 内插入，模型立刻看到 | 内层每轮迭代后（`:310`） |
    | `follow_ups` | **追加**：当前 turn 结束后开新 turn | 外层（`:335`） |

    **为什么不能合成一个迭代器**：那样语义就退化成「到达时机决定一切」——
    用户在工具执行到一半时点「追加」，实际却插进了当前 turn。
    每条消息 append 到 session 树 + store 落盘；给模型 session.history() 重建。
    """
    tools = tuple(registry.specs())
    assembler = context_manager if context_manager is not None else ContextManager()
    if procedural_context is not None and procedural is None:
        raise ValueError("procedural_context requires a Procedural instance")
    turn_prompt = task
    turn = start_turn - 1
    handoff_request: HandoffRequest | None = None
    total_steps = 0
    compacted = False  # run 内是否压缩过（决策 6 方案 A：布尔标志）

    def _cancelled() -> bool:
        return cancel is not None and cancel.is_set()

    while True:  # 外层：用户消息循环
        if user_message_appended:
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
                # `start_turn()` 的语义保证 message 是 UserMessage；收窄类型
                # 让静态检查（Pylance strict / pyright）能通过 `dataclasses.replace`。
                assert isinstance(start_entry.message, UserMessage)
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
        user_message_appended = False  # 只跳过第一次

        turn += 1
        await bus.dispatch(Event.turn_start(turn=turn, input=turn_prompt, agent=agent))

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
        end_reason = "stop"  # 内层正常走完（模型不再要工具）→ 覆盖成 stop
        assistant = None
        while steps < max_steps:  # 内层：模型 ↔ 工具循环
            if _cancelled():
                end_reason = "cancelled"
                break
            steps += 1

            # **重派发**：resume 时上一轮挂起的委派工具（无 tool_result）要先补完，
            # 否则模型看到「tool_use 没结果」（子审批后父 resume 时就是这种情况）。
            # **只打缺结果的 tool_use**：整条重派发会把已经执行过的工具再跑一遍
            # （重复副作用 + 重复 tool_result）。补完后自动跳过。
            incomplete = _incomplete_tool_uses(session)
            if incomplete is not None:
                source_msg, missing = incomplete
                # `AssistantMessage.tool_uses` 是**派生属性**（从 `content` 里筛 ToolUseContent），
                # 不是 dataclass 字段，所以只能换 `content`。
                synthetic = replace(source_msg, content=missing)
                try:
                    outcome = await dispatch_tools(bus, registry, synthetic, cancel=cancel)
                except asyncio.CancelledError:
                    await _persist_cancelled_tools(session, store, bus, synthetic, "cancelled")
                    raise
                for r in outcome.results:
                    await _append_and_persist(session, store, r)
                if outcome.suspended:
                    end_reason = "waiting_input"
                    break
                if outcome.handoff is not None:
                    handoff_request = outcome.handoff
                    end_reason = "handoff"
                    break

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
            ttft_ms: float | None = None  # 首 token（任意类型，标准 TTFT）
            ttfr_ms: float | None = None  # 首正文 token（答案开始，标准 TTFR）
            async for stream_event in provider.stream(req_messages, req_tools):
                if isinstance(stream_event, TextDelta):
                    if ttft_ms is None:
                        ttft_ms = (time.monotonic() - stream_start) * 1000
                    if ttfr_ms is None:
                        ttfr_ms = (time.monotonic() - stream_start) * 1000
                    await bus.dispatch(Event.provider_stream(kind="text", data=stream_event.text))
                elif isinstance(stream_event, ReasoningDelta):
                    if ttft_ms is None:
                        ttft_ms = (time.monotonic() - stream_start) * 1000
                    await bus.dispatch(
                        Event.provider_stream(kind="reasoning", data=stream_event.text)
                    )
                elif isinstance(stream_event, Completed):
                    assistant = stream_event.message

            if assistant is None:
                end_reason = "no_response"
                break
            assert assistant is not None

            # TTFT / TTFR 写入消息 metadata（落盘可回放）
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

            # 工具派发：`dispatch_tools` 保证 results 数量 == tool_uses 数量，
            # 所以这里不需要任何「补齐 tool_result」的分支。
            if assistant.tool_uses:
                if _cancelled():
                    await _persist_cancelled_tools(session, store, bus, assistant, "cancelled")
                    end_reason = "cancelled"
                    break
                try:
                    outcome = await dispatch_tools(bus, registry, assistant, cancel=cancel)
                except asyncio.CancelledError:
                    # 强制中断：结果未知 → 全部标 cancelled，再让取消继续传播
                    await _persist_cancelled_tools(session, store, bus, assistant, "cancelled")
                    raise
                for r in outcome.results:
                    await _append_and_persist(session, store, r)
                if outcome.suspended:
                    # `ask` 挂起：树暂时不完整（等 approve/deny 补），**不能继续调模型**
                    # ——否则模型看到 [blocked] 会自己绕过审批继续答。
                    end_reason = "waiting_input"
                    break
                if outcome.handoff is not None:
                    handoff_request = outcome.handoff
                    end_reason = "handoff"
                    break

            # steering：当前迭代后检查，若有则作为新用户消息继续内层
            steering = await _drain(user_messages)
            if steering is not None:
                # **派事件**：recorder 把它写进当前 turn span 的 `attrs.steering`，
                # 否则 steer 只在 LLM prompt 里顺带出现，trace 里没有结构化落点。
                await bus.dispatch(Event.turn_steering(text=steering, turn=turn))
                await _append_and_persist(session, store, Message.user(steering))
                continue

            if assistant.stop_reason != "tool_use":
                end_reason = assistant.stop_reason
                break  # 内层结束（模型不再调用工具）

        # **步数用尽**：`while` 条件是 `steps < max_steps`，靠自然退出时
        # `end_reason` 还是初值 `stop` —— 不改的话超步数和正常结束没区别，
        # 前端就看不到「回答被截断」的提示。
        if end_reason == "stop" and steps >= max_steps and assistant is not None:
            if assistant.stop_reason == "tool_use":
                end_reason = "max_steps"
        total_steps += steps

        # 外层 turn 收尾；工具步骤和 steering 不单独派发。
        if end_reason == "stop" and assistant is not None and not assistant.tool_uses:
            end_entry = session.turn_end_entry(start_entry.id)
            session.version = await store.update_metadata(
                session.id, session.version, end_entry.id, end_entry.message.metadata
            )
            session.entries[end_entry.id] = end_entry
        await bus.dispatch(Event.turn_end(stop_reason=end_reason))

        # refrain / handoff / **waiting_input**：立即结束 run —— 不能在这里吃 follow-up。
        # · refrain：禁止继续；
        # · handoff：交回 runner 换人（吃了会被「交接前的 agent」当成自己的下一轮）；
        # · waiting_input：工具挂起等审批，**此时开新 turn 会把 user 消息插进
        #   `assistant(tool_calls)` 与它的 `tool_result` 之间** → 下轮请求
        #   provider 直接 400（`an assistant message with tool_calls must be
        #   followed by tool messages`，实测）。
        if end_reason in ("refrained", "handoff", "waiting_input"):
            break

        # follow-up：内层结束后检查，若有则开启新的外层迭代。
        # 先 `follow_ups`（用户明确说「排队追加」），再 `user_messages`
        # —— 后者是兜底：steering 恰好在 turn 结束的那一瞬到达，不能被丢掉。
        follow_up = await _drain(follow_ups)
        if follow_up is None:
            follow_up = await _drain(user_messages)
        if follow_up is None:
            break  # run 结束
        turn_prompt = follow_up

    return LoopResult(
        messages=session.history(),
        handoff=handoff_request,
        steps_used=total_steps,
        turns_used=turn - (start_turn - 1),
        end_reason=end_reason,
    )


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
    # **关掉记忆 + 没有知识库 → 完全没东西可查**。不发空事件，
    # 否则 trace 上会冒出一条 `retrieve memory` 但 results=0 的噪音。
    has_memory = getattr(cognition, "memory", None) is not None
    has_knowledge = getattr(cognition, "knowledge", None) is not None
    if not has_memory and not has_knowledge:
        return []
    # **只剩知识库、且用户压根没有语料库 → 干脆不查**。
    # `cognition.knowledge` 是 app 级共享的（表连接存在），但可能**一条数据都没有**
    # —— 这时发一条 `retrieve knowledge`（results=0）纯属噪音，每次 turn 都多
    # 一次向量/BM25 查询和一条 trace。会话显式配了 `corpora` 就跳过这个检查
    # （用户明确要查那几个库）。
    knowledge = getattr(cognition, "knowledge", None)
    if has_knowledge and not has_memory and not corpora and knowledge is not None:
        try:
            existing = await knowledge.corpora(scopes=scopes)
        except Exception:  # noqa: BLE001 — 查不到就当「没有」，别拦住检索
            existing = None
        if existing is not None and len(existing) == 0:
            return []

    # **来源要如实标**：会话关了记忆后只剩知识库，还写 `memory` 会让人以为
    # 「关了记忆怎么还在查记忆」（实测反馈）。
    if has_memory and has_knowledge:
        retrieve_source = "memory+knowledge"
    elif has_memory:
        retrieve_source = "memory"
    else:
        retrieve_source = "knowledge"

    # **先门控、再检索**：`gate.decide` 自己会调一次 LLM（产生 `memory.gate`
    # 的 `model_call` span）。放在 `retrieve_started` 之前发，trace 上的顺序
    # 才是「先判断要不要查 → 再查」，`retrieve` 的耗时也只包含真正的检索。
    decision = None
    try:
        decision = await cognition.decide(query, context=context)
    except Exception:  # noqa: BLE001 — 门控失败按「不检索」处理，不中断 run
        decision = None
    if decision is not None and not decision.retrieve:
        return []
    search_query = (decision.query if decision is not None else "") or query

    query_hash = hashlib.md5(search_query.encode()).hexdigest()[:16]
    await bus.dispatch(
        Event.retrieve_started(
            query_hash=query_hash,
            query=search_query[:200],
            source=retrieve_source,
        )
    )
    start = time.monotonic()
    documents: tuple[str, ...] = ()
    hits: tuple[RetrievedHit, ...] = ()
    try:
        # `use_gate=False`：上面已经判定过了，再判一次会多一次 LLM 调用
        result = await cognition.retrieve(
            search_query, scopes=scopes, corpora=corpora, use_gate=False
        )
        status = result.status
        ids, scores, documents, hits = _retrieve_event_fields(result)
    except Exception:  # noqa: BLE001 - 检索失败不中断 run
        result = None
        status = "failed"
        ids, scores, documents, hits = [], [], (), ()
    latency = time.monotonic() - start
    await bus.dispatch(
        Event.retrieve_completed(
            query_hash=query_hash,
            status=status,
            result_ids=tuple(ids),
            scores=tuple(scores),
            latency=latency,
            result_count=len(ids),
            source=retrieve_source,
            scopes=scopes,
            documents=documents,
            hits=hits,
        )
    )
    if status != "ok" or result is None or not ids:
        return []

    return [Message.evidence(_render_evidence(result))]


def _retrieve_event_fields(
    bundle: Any,
) -> tuple[list[str], list[float], tuple[str, ...], tuple[RetrievedHit, ...]]:
    """把检索结果转成「一一对齐」的 ids / scores / documents。

    **唯一来源是 `bundle.refs`**：它已去重（三源各一条）、按分数降序。
    以前用 `[*result.knowledge, *result.refs]` 拼 documents、却用
    semantic→episodic→knowledge 拼 ids/scores —— 知识命中在 documents 里出现两次，
    且两者顺序不同，trace 表里 id 与正文是错位的（实测踩到）。

    `documents` 只用于 trace 展示，按前 10 条截断到 200 字；
    `hits` 是**完整结构化记录**（完整正文 / 来源 / locator），评测侧用它。
    """
    refs: list[Any] = list(getattr(bundle, "refs", ()) or ())
    ids: list[str] = [str(ref.source_id) for ref in refs]
    scores: list[float] = [float(ref.score) for ref in refs]
    documents: tuple[str, ...] = tuple((ref.content or "")[:200] for ref in refs[:10])
    hits: tuple[RetrievedHit, ...] = tuple(
        RetrievedHit(
            id=str(ref.source_id),
            content=str(ref.content or ""),
            score=float(ref.score),
            source_kind=str(ref.source_kind),
            source=str(getattr(ref, "source", "") or ""),
            locator=str(getattr(ref, "locator", "") or ""),
            source_version=str(getattr(ref, "source_version", "") or ""),
        )
        for ref in refs
    )
    return ids, scores, documents, hits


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
    """兼容包装：真正实现已下沉到 `Session.append_and_persist`。"""
    await session.append_and_persist(store, message)


async def _drain(source: AsyncIterator[str] | None) -> str | None:
    """从消息源取一条消息；无来源或已耗尽返回 None。"""
    if source is None:
        return None
    try:
        return await source.__anext__()
    except StopAsyncIteration:
        return None


def _incomplete_tool_uses(
    session: Session,
) -> tuple[AssistantMessage, tuple[Any, ...]] | None:
    """找 leaf 路径上「有 tool_use 但缺 tool_result」的最后一条 assistant，
    返回 `(该条 assistant, 缺结果的 tool_use 子集)`；没有则 `None`。

    resume（审批后续跑 / 子审批后父 resume）时，session 里可能有 tool_use 没结果。
    **只返回缺失的子集**：整条重派发会把已经执行过的工具再跑一遍（重复副作用）。
    """
    path = session.collect(stop_at_first_kept=False)
    resolved: set[str] = set()
    for entry in path:
        for part in getattr(entry.message, "content", ()) or ():
            if getattr(part, "type", "") == "tool_result":
                tid = getattr(part, "tool_use_id", "") or ""
                if tid:
                    resolved.add(tid)
    for entry in reversed(path):
        msg = entry.message
        if not isinstance(msg, AssistantMessage):
            continue
        missing = tuple(
            use
            for use in (getattr(msg, "tool_uses", ()) or ())
            if getattr(use, "id", "") not in resolved
        )
        if missing:
            return msg, missing
    return None


async def _persist_cancelled_tools(
    session: Session,
    store: SessionStore,
    bus: EventBus,
    assistant: AssistantMessage,
    reason: str,
) -> None:
    """为每个 `tool_use` 补一条 cancelled 结果（取消路径的**唯一**实现）。

    session 树上 `assistant.tool_calls` 必须每条都有对应的 tool 消息，
    否则下一次请求 provider 直接 400。
    """
    for tool_use in assistant.tool_uses:
        await _append_and_persist(session, store, Message.tool(tool_use.id, reason, is_error=True))
        await bus.dispatch(
            Event.tool_execution_end(
                tool_use_id=tool_use.id,
                is_error=True,
                name=tool_use.name,
                result_preview=reason,
            )
        )
