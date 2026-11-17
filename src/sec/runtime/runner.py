"""运行编排器。

组装 provider / registry / system prompt，派发 run 级事件，执行 loop，收尾返回。
provider 默认从 Settings 构造，重试在 provider 层（SDK max_retries）。
会话持久化：run 开始恢复/创建 Session，结束把新增消息 append 到 SessionStore。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import ExitStack
from dataclasses import dataclass, replace
from typing import Any

from sec.agent.definition import AgentDefinition
from sec.cognition.api import Cognition
from sec.cognition.memory.api import MaintenanceResult, MemoryMaintenanceError
from sec.cognition.procedural import (
    Procedural,
    ProceduralContext,
    ProceduralMaintainer,
    ProceduralMaintenanceError,
    ProceduralMaintenanceResult,
)
from sec.config.settings import Settings
from sec.llm.anthropic_provider import AnthropicProvider
from sec.llm.base import ModelProvider
from sec.llm.calls import ModelCallRecord
from sec.llm.openai_provider import OpenAIProvider
from sec.messages.message import AnyMessage, AssistantMessage, Message, ToolResultMessage
from sec.observability.metering import UsageLedger
from sec.observability.tracing import bind_bus, span
from sec.runtime.assembly import HostResources, assemble
from sec.runtime.context import (
    CharCountEstimator,
    ContextBudget,
    ContextManager,
    LlmSummarizer,
)
from sec.runtime.hooks import (
    Block,
    Event,
    EventBus,
    HandoffEvent,
    HookContext,
    MemoryMaintenanceEvent,
    TurnEndEvent,
    bind_run_session,
)
from sec.runtime.loop import run_loop
from sec.runtime.resolver import ToolResolver
from sec.runtime.signals import HandoffRecord
from sec.runtime.turn import Turn
from sec.session.session import Session
from sec.session.state import PendingApproval, SessionStatus
from sec.storage.session_store import SessionStore, SessionTotals
from sec.tools.registry import ToolRegistry
from sec.tools.tool import Tool, ToolContext
from sec.utils.id import new_id
from sec.utils.logging import bind, configure, get_logger


@dataclass(frozen=True, slots=True)
class RunResult:
    """一次运行的最终结果。"""

    messages: list[AnyMessage]
    final: AssistantMessage | None = None
    session_id: str | None = None  # 会话 id，续跑时传回 run()
    memory_maintenance: tuple[MaintenanceResult, ...] = ()
    procedural_maintenance: tuple[ProceduralMaintenanceResult, ...] = ()
    approval_pending: bool = False  # 是否有待审批的工具调用（session WAITING_INPUT）
    pending_approval: tuple[PendingApproval, ...] = ()  # 挂起时待审批的队列（供 as_tool 上抛）
    model_calls: tuple[ModelCallRecord, ...] = ()  # 全部 LLM 调用记录（含主对话）
    session_totals: SessionTotals | None = None  # 会话累计用量（跨 run 持久化）
    cancelled: bool = False  # 是否被外部中断（session = CANCELLED）
    handoffs: tuple[HandoffRecord, ...] = ()  # 本次 run 的交接链（审计用，可序列化）

    @property
    def aux_usage(self) -> tuple[ModelCallRecord, ...]:
        """辅助调用记录（排除主对话 chat）。"""
        return tuple(c for c in self.model_calls if c.kind != "chat")


logger = get_logger(__name__)


async def run(
    settings: Settings,
    registry: ToolRegistry,
    system_prompt: str,
    task: str,
    max_steps: int | None = None,
    bus: EventBus | None = None,
    provider: ModelProvider | None = None,
    session_id: str | None = None,
    store: SessionStore | None = None,
    context_manager: ContextManager | None = None,
    cognition: Cognition | None = None,
    procedural_context: ProceduralContext | None = None,
    user_id: str = "local",
    parent_session_id: str | None = None,
    corpora: tuple[str, ...] | None = None,
    memory_maintenance_threshold: int | None = None,
    memory_maintenance_batch: int | None = None,
    procedural_maintenance_threshold: int | None = None,
    max_handoffs: int = 3,
    user_messages: AsyncIterator[str] | None = None,
    follow_ups: AsyncIterator[str] | None = None,
    agent: str = "",
    cancel: Any = None,
    resume_turn: bool | None = None,
) -> RunResult:
    """组装并执行一次完整运行。

    provider 缺省时从 settings 构造；store 缺省时从 settings 创建。
    session_id 有则恢复会话历史，无则新建；返回 result.session_id 供续跑。
    context_manager 显式传入优先，否则从 settings 构建（若开启压缩）。
    user_id 是唯一身份入口：会话归属 + 记忆 scope + procedural 用户全部由它派生。
    corpora 限定知识库范围（`AgentBindings.knowledge` 装配后由这里传入）。
    cognition 显式传入时，每 turn 前检索证据（事实记忆 + 情景 + 知识）注入 context
    （不落盘）；`cognition.procedural` 存在时加载规则/技能到 system 上下文。
    行为维护仅在显式提供 maintainer、context 与正整数 threshold 时自动执行。
    """
    # 组件只有一个入口 `cognition=`；`procedural` 从中取（`Agent(skills=...)` 已合成）
    procedural = cognition.procedural if cognition is not None else None
    procedural_maintainer: ProceduralMaintainer | None = None
    # user_id 是唯一身份入口：会话归属 / 记忆 scope / procedural 用户全部派生自它
    if not user_id.strip():
        raise ValueError("user_id must be nonempty")
    if procedural_context is not None:
        if procedural_context.user_id not in (None, user_id):
            raise ValueError(
                "ProceduralContext.user_id is derived from run(user_id=...); "
                f"got {procedural_context.user_id!r} vs {user_id!r}"
            )
        # 注入运行身份：之后所有 source 解析与 scope 校验都用它
        procedural_context = replace(procedural_context, user_id=user_id)
    if procedural is not None:
        procedural_maintainer = getattr(procedural, "maintainer", None)
    if procedural_context is not None and procedural is None:
        raise ValueError("procedural_context requires cognition.procedural (or skills=)")
    if procedural_maintenance_threshold is not None:
        if (
            type(procedural_maintenance_threshold) is not int
            or procedural_maintenance_threshold <= 0
        ):
            raise ValueError("procedural maintenance threshold must be a positive integer")
        if procedural_maintainer is None or procedural is None or procedural_context is None:
            raise ValueError(
                "automatic procedural maintenance requires maintainer, Procedural and context"
            )
        assert procedural_context is not None
        procedural_maintainer.validate(procedural_context)
    bus = bus or EventBus()
    ledger = UsageLedger()

    async def _on_call(record: ModelCallRecord) -> None:
        ledger.record(record)
        await bus.dispatch(Event.model_call(record))

    # 自建的 provider 由本函数负责关闭（否则 run_sync 反复调用时
    # 首个 loop 关闭后，AsyncClient.__del__ 会抛 Event loop is closed）
    owns_provider = provider is None
    provider = provider or _build_provider(settings, on_call=_on_call)
    actual_max_steps = max_steps if max_steps is not None else settings.max_steps
    store = store or SessionStore.from_settings(settings)
    if memory_maintenance_threshold is not None:
        if type(memory_maintenance_threshold) is not int or memory_maintenance_threshold <= 0:
            raise ValueError("memory maintenance threshold must be a positive integer")
        if cognition is None:
            raise ValueError("automatic maintenance requires cognition= with a Memory")
        cognition.validate_maintenance(store, user_id)
    if context_manager is None and settings.context_compression:
        context_manager = _build_context_manager(settings, provider)

    # 恢复/创建会话
    session = await _load_or_create_session(store, session_id, user_id, parent_session_id)
    bus.set_context(HookContext(session=session, store=store))
    # 观测：日志级别 + run 级上下文（session_id/trace_id 缝合到日志）
    configure(getattr(logging, settings.log_level.upper(), logging.INFO))
    bind(session_id=session.id, trace_id=bus.context.trace_id)
    if cognition is not None and cognition.memory is not None:
        session.unconsolidated_turns(user_id)
    if procedural_maintenance_threshold is not None:
        assert procedural_maintainer is not None and procedural_context is not None
        procedural_maintainer.pending_turns(session, procedural_context)

    # Input（可替换输入）
    # **早事件也要裹 `bind_run_session`**：`agent_start` 发生在主循环的
    # `with bind_run_session(session.id)`（下方）之前，不裹的话它的 `session_id`
    # 是空串（子 run 则是父的 session），而 `turn_start` / `tool_*` 带的是
    # `session.id`。`TraceRecorder` 按 `session_id` 分 run 状态，两拨进两个
    # state，非根事件因 `root is None` 被丢弃 → trace 只剩 run 一个 span
    # （实测）。`input` / `before_agent_start` 触发的护栏事件同理，必须和
    # `agent_start` 落在同一个 state，否则「input 护栏」的 span 也挂不上根。
    with bind_run_session(session.id):
        decision = await bus.dispatch(Event.input(text=task))
        if isinstance(decision, Block):
            return await _finish_early(
                RunResult(messages=[], session_id=session.id), provider, owns_provider
            )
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
            return await _finish_early(
                RunResult(messages=[], session_id=session.id), provider, owns_provider
            )
        if decision is not None:
            system_prompt = decision.system_prompt

        await bus.dispatch(Event.agent_start(system_prompt=system_prompt, task=task))

    # 执行（loop 内实时建树）；断点续跑：上次 FAILED 则 resume_turn=True（user 已在树上）
    # 审批恢复：approve/deny 后 RUNNING + pending turn + 末尾 tool_result 也 resume。
    # 三态：
    # - `None` → 用下面的自动判据（断点续跑 / 审批恢复）
    # - `True`  → 强制续跑（`Agent.regenerate`：leaf 已指回 user 消息）
    # - `False` → 强制**新 turn**（`mode=replace`：用户发了新消息，旧任务作废）
    #
    # 用 `or` 合并会导致显式 `False` 被自动判据覆盖 —— 那样「停止后发送」
    # 会变成「把被取消的旧任务接着跑完」（实测：新消息丢了，旧任务的 800 字
    # 文章被重新生成）。
    if resume_turn is None:
        resume_turn = (
            session.status in (SessionStatus.FAILED, SessionStatus.CANCELLED)
            and session.pending_turn_start() is not None
        ) or (
            session.status == SessionStatus.RUNNING
            and session.pending_turn_start() is not None
            and _last_is_tool_result(session)
        )
    # `approve()` / `deny()` 已把状态改成 RUNNING（为了让下面这段能续跑），
    # 这里再转一次会撞「running → running」非法迁移。
    if session.status != SessionStatus.RUNNING:
        session.transition(SessionStatus.RUNNING)
        await store.update_status(session.id, str(session.status))
    reports: list[MaintenanceResult] = []
    procedural_reports: list[ProceduralMaintenanceResult] = []
    listeners = ExitStack()
    if memory_maintenance_threshold is not None:
        assert cognition is not None
        maintenance_memory = cognition
        scope = user_id
        threshold = memory_maintenance_threshold
        failed = False

        async def maintain_on_end(event: TurnEndEvent, context: HookContext) -> None:
            nonlocal failed
            if failed or event.stop_reason != "stop":
                return
            try:
                pending = session.unconsolidated_turns(scope)
            except ValueError as exc:
                reports.append(
                    MaintenanceResult(
                        session.id,
                        scope,
                        status="failed",
                        stage="source",
                        error=str(exc),
                    )
                )
                failed = True
                return
            if len(pending) < threshold:
                return
            # **正文已经出完了，但这里还要调 LLM 抽事实** —— 不通知前端的话，
            # 界面会一直停在「生成中」，用户以为卡住了。
            # 同时包一个父 span：`memory.extract` / `procedural.extract` 原本
            # 是 run 的平级子节点，`turn` 之后一大段看起来像「空白」。
            await bus.dispatch(
                MemoryMaintenanceEvent(stage="start", target="facts", turns=len(pending)),
            )
            try:
                # `span()` 靠 `current_bus()` 找 bus，而这里已经不在
                # `run_loop` 的 `bind_bus` 作用域里了 —— 必须显式绑，
                # 否则维护内部所有 span（含 git / embedding）全静默 no-op。
                # `bind_run_session` 同理：维护阶段的 `span_start/end` 也要带上
                # 本 run 的 `session_id`，否则会被 recorder 归到空 state 丢掉。
                with bind_bus(bus), bind_run_session(session.id):
                    async with span("maintenance · memory", kind="maintenance", turns=len(pending)):
                        result = await maintenance_memory.maintain(
                            session,
                            store,
                            scope=scope,
                            max_turns=memory_maintenance_batch,
                        )
                reports.append(result)
            except MemoryMaintenanceError as exc:
                reports.append(exc.result)
                failed = True
                # **必须打日志**：trace 上只会显示 `status=error`，错误被吞掉的话
                # 用户只看到「记忆管理出错」而无从自查（实测反馈）。
                logger.warning(
                    "记忆整理失败（session=%s scope=%s stage=%s）: %s",
                    session.id,
                    scope,
                    exc.result.stage,
                    exc.result.error,
                )
                await bus.dispatch(
                    MemoryMaintenanceEvent(
                        stage="failed", target="facts", detail=str(exc.result.error or "")
                    ),
                )
            else:
                await bus.dispatch(
                    MemoryMaintenanceEvent(
                        stage="done",
                        target="facts",
                        detail=f"新增 {getattr(result, 'added', 0)} 条",
                    ),
                )

        listeners.callback(bus.on(Event.TURN_END, maintain_on_end))
    if procedural_maintenance_threshold is not None:
        assert procedural_maintainer is not None and procedural_context is not None
        maintainer = procedural_maintainer
        maintenance_context = procedural_context
        procedural_threshold = procedural_maintenance_threshold
        procedural_failed = False

        async def maintain_procedural_on_end(event: TurnEndEvent, context: HookContext) -> None:
            nonlocal procedural_failed
            if procedural_failed or event.stop_reason != "stop":
                return
            try:
                pending = maintainer.pending_turns(session, maintenance_context)
            except ValueError as exc:
                # 和 memory 同理：不日志的话用户只看到「程序记忆整理出错」，无从自查
                logger.warning("程序记忆整理失败（session=%s stage=source）: %s", session.id, exc)
                procedural_reports.append(
                    ProceduralMaintenanceResult(
                        session.id,
                        maintainer.repository.scope,
                        status="failed",
                        stage="source",
                        error=str(exc),
                    )
                )
                procedural_failed = True
                return
            except ProceduralMaintenanceError as exc:
                procedural_reports.append(exc.result)
                procedural_failed = True
                logger.warning(
                    "程序记忆整理失败（session=%s stage=%s）: %s",
                    session.id,
                    getattr(exc.result, "stage", "?"),
                    getattr(exc.result, "error", ""),
                )
                return
            if len(pending) < procedural_threshold:
                return
            try:
                # 和 memory 维护同样处理：绑 bus + 包一个 maintenance 父 span，
                # 否则内部的 git / embedding 子 span 拿不到 bus（静默 no-op），
                # 这一段在 trace 上就是纯空白。
                # `bind_run_session` 同理：维护阶段的 span 也要带上本 run 的
                # `session_id`，否则会被 recorder 归到空 state 丢掉。
                with bind_bus(bus), bind_run_session(session.id):
                    async with span(
                        "maintenance · procedural",
                        kind="maintenance",
                        turns=len(pending),
                    ):
                        procedural_reports.append(
                            await maintainer.maintain(session, store, context=maintenance_context)
                        )
            except ProceduralMaintenanceError as exc:
                procedural_reports.append(exc.result)
                procedural_failed = True
                logger.warning(
                    "程序记忆整理失败（session=%s stage=%s）: %s",
                    session.id,
                    getattr(exc.result, "stage", "?"),
                    getattr(exc.result, "error", ""),
                )

        listeners.callback(bus.on(Event.TURN_END, maintain_procedural_on_end))

    try:
        # 绑定 bus 到 contextvar：业务代码（含工具内部）可直接 span("name")
        # `bind_run_session` 让**这个 run 自己的**事件带上 `session_id`；
        # 子 run（`as_tool`）是嵌套的 `run()`，它的 contextvar 会覆盖父的、
        # 结束后自动恢复 —— 所以并行子 run 的 span 不再混进父树。
        with bind_bus(bus), bind_run_session(session.id):
            # 交接编排：每个 agent 跑一次 run_loop，交接后换 registry/system_prompt 重入。
            # session 不变（历史延续），`max_steps` 是**全局预算**（交接也消耗）。
            turn = Turn(
                registry=registry,
                prompt=system_prompt,
                task=task,
                name=agent,
                user_appended=resume_turn,
                corpora=corpora or (),
            )
            handoff_records: list[HandoffRecord] = []
            handoff_rejections = 0
            budget = actual_max_steps
            # **turn 计数跨 agent 连续**：交接换人但仍是同一个 run，turn #N 不该
            # 每个 agent 都从 1 重来（否则 trace 里两个 turn #1，分不清先后）。
            next_turn = 1
            while True:
                loop_result = await run_loop(
                    bus,
                    provider,
                    turn.registry,
                    turn.prompt,
                    turn.task,
                    budget,
                    session=session,
                    store=store,
                    context_manager=context_manager,
                    agent=turn.name,
                    start_turn=next_turn,
                    # runner 已经 append 过 user 消息（交接说明 / 拒绝说明）时，
                    # 不能再让 loop 追加（否则同一个请求进会话两次）
                    user_message_appended=turn.user_appended,
                    cognition=cognition,
                    procedural=procedural,
                    procedural_context=procedural_context,
                    user_id=user_id,
                    corpora=corpora,
                    user_messages=user_messages,
                    follow_ups=follow_ups,
                    cancel=cancel,
                )
                messages = loop_result.messages
                # 记下本轮的结束原因（交接时以**最后一个** agent 的为准）
                loop_end_reason = loop_result.end_reason
                # turn 计数往后顺延（这个 agent 用掉了几段外层 turn）
                next_turn += loop_result.turns_used
                # 全局步数预算：扣掉**这个 agent 实际用掉的步数**
                # （不是「交接一次扣 1」——那会让 3 个 agent 各跑满 max_steps）
                budget = max(1, budget - max(0, loop_result.steps_used))
                if loop_result.handoff is None:
                    # **给本次的审批打上「当前执行 agent」**：approve 要用它解析
                    # 正确的 registry（交接后工具属于新 agent）。只标未标注的，
                    # 避免把旧 pending 覆盖掉。
                    if loop_result.end_reason == "waiting_input" and turn.name:
                        stamped = tuple(
                            replace(p, agent=turn.name) if not p.agent else p
                            for p in session.pending_approval
                        )
                        if stamped != session.pending_approval:
                            session.pending_approval = stamped
                            await store.set_pending_approval(session.id, stamped)
                    break
                request = loop_result.handoff
                if len(handoff_records) >= max_handoffs:
                    # 超限：**不换 agent**。session 里已经有「[handoff to X]」的
                    # tool_result，直接结束会让续跑的模型以为交接完成，所以先追加
                    # 一条说明让当前 agent 自己处理。
                    #
                    # **只提醒一次**：`budget` 有 `max(1, ...)` 保底，如果模型坚持
                    # 要转，`continue` 会无限循环（每次空转一整轮对话）。第二次
                    # 还来就直接结束。
                    if handoff_rejections >= 1:
                        logger.warning(
                            "handoff rejected twice, ending run",
                            extra={"agent": request.from_agent, "target": request.to_agent},
                        )
                        break
                    handoff_rejections += 1
                    rejection = Message.user(
                        f"[交接被拒绝] 已达 max_handoffs={max_handoffs}，"
                        f"请直接处理，不要再转交给 {request.to_agent}。"
                    )
                    await session.append_and_persist(store, rejection)
                    turn = turn.reject(rejection.text)
                    continue
                handoff_records.append(request.to_record())
                # 交接说明进会话（role=user：下一个 agent 的视角是「有人请求我处理」）
                notice = replace(
                    Message.user(request.task),
                    metadata={"sec.handoff": {"from": request.from_agent, "to": request.to_agent}},
                )
                await session.append_and_persist(store, notice)
                await bus.dispatch(HandoffEvent.from_request(request))
                turn = turn.hand_off(request)
                # **不改 `session.agent_id`**：它是「用户选的 agent」（下次 run 用哪个），
                # 而交接后当前执行者是临时的。写进去会把前端的 agent 选择器改掉
                # （实测反馈：选了 orchestrator，交接后 UI 变成 code-reviewer）。
                # 审批需要的是「当前执行者」—— 那个记在 `PendingApproval.agent` 上。
    except asyncio.CancelledError:
        # CancelledError 继承 BaseException，必须单独捕（except Exception 抓不到）
        await _safe_transition(store, session, SessionStatus.CANCELLED)
        raise
    except Exception:
        await _safe_transition(store, session, SessionStatus.FAILED)
        raise
    finally:
        listeners.close()

    # 状态收尾（消息已在 loop 内实时落盘，runner 不再批量持久化）
    # WAITING_INPUT（审批挂起）时不转 DONE，等 approve/deny 恢复。
    was_cancelled = cancel is not None and cancel.is_set()
    if session.status != SessionStatus.WAITING_INPUT:
        session.transition(SessionStatus.CANCELLED if was_cancelled else SessionStatus.DONE)
        await store.update_status(session.id, str(session.status))

    await bus.dispatch(Event.agent_before_settle())
    # `stop_reason` 必须用 **loop 的 end_reason**：`max_steps` 是循环退出条件，
    # 最后一条 assistant 的 `stop_reason` 还是 `tool_use`，从消息上取会误报。
    final_stop = loop_end_reason or ("cancelled" if was_cancelled else "")
    # 最后一次 assistant 的正文 —— trace 页最外层的 `Output` 用它
    final_text = ""
    for message in reversed(messages):
        if isinstance(message, AssistantMessage) and message.text.strip():
            final_text = message.text
            break
    await bus.dispatch(
        Event.agent_end(stop_reason=final_stop, output=final_text, session_id=session.id)
    )

    final = None
    for m in reversed(messages):
        if isinstance(m, AssistantMessage):
            final = m
            break

    result = RunResult(
        messages=messages,
        final=final,
        session_id=session.id,
        memory_maintenance=tuple(reports),
        procedural_maintenance=tuple(procedural_reports),
        approval_pending=session.status == SessionStatus.WAITING_INPUT,
        pending_approval=session.pending_approval,
        model_calls=ledger.calls,
        session_totals=await store.load_totals(session.id, user_id=user_id),
        cancelled=was_cancelled,
        handoffs=tuple(handoff_records),
    )
    if owns_provider:
        await provider.aclose()
    return result


async def _finish_early(
    result: RunResult, provider: ModelProvider, owns_provider: bool
) -> RunResult:
    """早退路径也要关掉自建 provider（否则异步客户端泄漏到下一次 loop）。"""
    if owns_provider:
        await provider.aclose()
    return result


async def _load_or_create_session(
    store: SessionStore,
    session_id: str | None,
    user_id: str,
    parent_session_id: str | None = None,
) -> Session:
    """恢复已有会话，或新建（含持久化）。

    三态：
    - 有权 → 恢复
    - 真的不存在 → 用传入的 id 创建（支持调用方预分配 id）
    - 存在但属于别人 → 报错，**绝不覆盖**（否则会丢他人数据）

    最后一条的文案不区分「不存在」与「无权限」，避免通过 session_id 探测他人数据。
    """
    if session_id:
        snapshot = await store.load(session_id, user_id=user_id)
        if snapshot is not None:
            return Session.from_snapshot(snapshot)
        # 存在性探测（不校验归属）：已存在说明是别人的会话
        if await store.load(session_id) is not None:
            raise ValueError(f"session {session_id!r} is not available for this run")
        session = Session(id=session_id)
        await store.create_session(session_id, user_id=user_id, parent_session_id=parent_session_id)
        return session
    session = Session(id=new_id())
    await store.create_session(session.id, user_id=user_id, parent_session_id=parent_session_id)
    return session


def _last_is_tool_result(session: Session) -> bool:
    """树上最后一个消息是否为工具结果（审批恢复判断）。"""
    path = session.collect(stop_at_first_kept=False)
    return bool(path) and isinstance(path[-1].message, ToolResultMessage)


async def _safe_transition(store: SessionStore, session: Session, target: SessionStatus) -> None:
    """状态迁移 + 落库；**非法迁移只记日志、不抛**。

    为什么：异常路径（`except Exception`）里再抛一个 `ValueError: 非法迁移
    waiting_input -> failed` 会把**原始异常盖掉**，排障时只看到状态机报错，
    看不到真正的失败原因（实测：approve 后 resume 的版本冲突被盖成迁移错误）。
    """
    if session.status == target:
        return
    try:
        session.transition(target)
    except ValueError:
        logger.warning("跳过状态迁移 %s -> %s（session=%s）", session.status, target, session.id)
        return
    await store.update_status(session.id, str(session.status))


async def _resolve_pending(
    store: SessionStore,
    session_id: str,
    tool_use_id: str,
    user_id: str | None = None,
    *,
    require_waiting: bool = True,
) -> tuple[Session, PendingApproval]:
    """校验会话存在待审批工具，返回 session + 目标。

    `require_waiting=False` 用于**批量审批**：一条 assistant 里可能同时挂起多个
    破坏性工具，批完第一个后 `_finish_approval` 已把状态改成 RUNNING，
    再批第二个会被「not waiting for approval」挡住。
    """
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        raise ValueError(f"session not found: {session_id!r}")
    session = Session.from_snapshot(snapshot)
    if require_waiting and session.status != SessionStatus.WAITING_INPUT:
        raise ValueError(f"session {session_id!r} is not waiting for approval")
    target = next((p for p in session.pending_approval if p.tool_use_id == tool_use_id), None)
    if target is None:
        raise ValueError(f"no pending approval for tool_use_id {tool_use_id!r}")
    return session, target


async def approve(
    store: SessionStore,
    registry: ToolRegistry,
    session_id: str,
    tool_use_id: str,
    arguments: dict[str, Any] | None = None,
    *,
    user_id: str = "local",
    require_waiting: bool = True,
) -> None:
    """批准待审批工具调用；arguments 非空时按修改后参数执行（采纳建议）。

    `require_waiting=False` 用于批量审批（见 `_resolve_pending`）。
    """
    session, target = await _resolve_pending(
        store, session_id, tool_use_id, user_id, require_waiting=require_waiting
    )
    args = arguments if arguments is not None else target.arguments
    tool = registry.get(target.name)
    if tool is None:
        result_message = Message.tool(tool_use_id, f"tool not found: {target.name}", is_error=True)
    else:
        result = await tool.run(args, ToolContext(tool_use_id=tool_use_id))
        result_message = ToolResultMessage(content=(result,))
    await session.append_and_persist(store, result_message)
    await _finish_approval(store, session, tool_use_id)


async def deny(
    store: SessionStore,
    session_id: str,
    tool_use_id: str,
    *,
    user_id: str = "local",
    require_waiting: bool = True,
) -> None:
    """拒绝待审批工具调用：写 [denied] 结果 + WAITING_INPUT → RUNNING。

    `require_waiting=False` 用于批量拒绝（见 `_resolve_pending`）。
    """
    session, target = await _resolve_pending(
        store, session_id, tool_use_id, user_id, require_waiting=require_waiting
    )
    result_message = Message.tool(tool_use_id, f"[denied] {target.name} 审批未通过", is_error=True)
    await session.append_and_persist(store, result_message)
    await _finish_approval(store, session, tool_use_id)


async def _finish_approval(store: SessionStore, session: Session, tool_use_id: str) -> None:
    """出队 + WAITING_INPUT → RUNNING（供 approve/deny 复用）。"""
    session.pending_approval = tuple(
        p for p in session.pending_approval if p.tool_use_id != tool_use_id
    )
    # 批量审批时可能已经是 RUNNING（上一条批完就转了），幂等处理
    if session.status == SessionStatus.WAITING_INPUT:
        session.transition(SessionStatus.RUNNING)
    await store.set_pending_approval(session.id, session.pending_approval)
    await store.update_status(session.id, str(session.status))


async def clear_pending_approval(
    store: SessionStore, session_id: str, tool_use_id: str, *, user_id: str = "local"
) -> None:
    """清掉父 session 里「已路由到子 session」的 pending，父转 RUNNING。

    as_tool 子 run 命中 HITL 时，父 session 挂了一条带 `sub_session_id` 的 pending；
    server 把它路由到子 session 审批后，再调这里清父 session 的这条 + 父转 RUNNING，
    之后父 `run(resume_turn=True)` 才能续跑。
    """
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        return
    session = Session.from_snapshot(snapshot)
    session.pending_approval = tuple(
        p for p in session.pending_approval if p.tool_use_id != tool_use_id
    )
    if session.status == SessionStatus.WAITING_INPUT:
        session.transition(SessionStatus.RUNNING)
    await store.set_pending_approval(session.id, session.pending_approval)
    await store.update_status(session.id, str(session.status))


def _build_context_manager(settings: Settings, provider: ModelProvider) -> ContextManager:
    """从 Settings 构建上下文管理器（压缩开启时）。"""
    threshold = int(settings.context_window_tokens * settings.compression_threshold)
    return ContextManager(
        estimator=CharCountEstimator(),
        budget=ContextBudget(
            context_window_tokens=settings.context_window_tokens,
            max_output_tokens=settings.max_output_tokens or 4096,
            compression_threshold=threshold,
        ),
        summarizer=LlmSummarizer(provider),
        keep_recent_tokens=settings.keep_recent_tokens,
    )


def _build_provider(settings: Settings, on_call: Any = None) -> ModelProvider:
    """按 settings.provider 分派，构造对应 Provider。"""
    if settings.provider == "openai":
        return OpenAIProvider(
            api_key=settings.openai_api_key or "",
            model=settings.openai_model,
            base_url=settings.openai_base_url,
            timeout=settings.timeout,
            max_output_tokens=settings.max_output_tokens,
            max_retries=settings.max_retries,
            on_call=on_call,
        )
    if settings.provider == "anthropic":
        return AnthropicProvider(
            api_key=settings.anthropic_api_key or "",
            model=settings.anthropic_model,
            timeout=settings.timeout,
            max_output_tokens=settings.max_output_tokens,
            max_retries=settings.max_retries,
            on_call=on_call,
        )
    raise ValueError(f"unsupported provider: {settings.provider!r}")


async def run_definition(
    definition: AgentDefinition,
    task: str,
    *,
    settings: Settings,
    resolver: ToolResolver,
    host: HostResources | None = None,
    builtins: tuple[Tool, ...] = (),
    extra_tools: tuple[Tool, ...] = (),
    cognition: Cognition | None = None,
    procedural_context: ProceduralContext | None = None,
    user_id: str = "local",
    corpora: tuple[str, ...] | None = None,
    bus: EventBus | None = None,
    provider: ModelProvider | None = None,
    session_id: str | None = None,
    store: SessionStore | None = None,
    context_manager: ContextManager | None = None,
    memory_maintenance_threshold: int | None = None,
    memory_maintenance_batch: int | None = None,
    procedural_maintenance_threshold: int | None = None,
    max_steps: int | None = None,
    max_handoffs: int | None = None,
    cancel: Any = None,
) -> RunResult:
    """从**可序列化的 `AgentDefinition`** 直接跑一次（装配 + 执行）。

    这是「服务重启后 Agent 不丢」的完整闭环：

    ```python
    payload = json.loads(row.payload)            # 从 DB 读
    definition = _decode(payload)                # 你的反序列化
    result = await run_definition(
        definition, "审查退款逻辑",
        settings=settings, resolver=DefaultToolResolver(),
        host=HostResources(skills=procedural.skills),
        cognition=cognition, user_id="alice",
    )
    ```

    装配结果自动接线：

    - `bindings.tools` → registry
    - `bindings.skills` → 自动生成 `load_skill` + `selected_skills`
      （`load_mode="preload"` 的进预加载）
    - `bindings.knowledge` → `corpora`
    - `bindings.handoffs` → 待 P4-3（当前忽略，装配层不消费）

    显式 `corpora=` / `procedural_context=` 优先于装配结果吗？**不**：
    定义里绑定的知识库/技能是 Agent 的能力边界，调用方不该覆盖——
    想调整请改定义。
    """
    resolved = assemble(
        definition,
        resolver=resolver,
        host=host,
        builtins=builtins,
        extra_tools=extra_tools,
    )

    # 技能来源：cognition.procedural > HostResources.skills
    # 有了它才能注入技能目录（第一层）与预加载正文（load_mode="preload"）。
    if host is not None and host.skills is not None:
        cognition = Cognition.attach_procedural(cognition, Procedural(skills=host.skills))
    has_procedural = cognition is not None and cognition.procedural is not None
    if resolved.selected_skills and has_procedural:
        procedural_context = replace(
            procedural_context or ProceduralContext(),
            selected_skills=resolved.selected_skills,
        )
    # 装配结果 → 运行时 harness 投影（`Turn`）；字段对齐处只在这里
    turn = Turn.from_assembled(resolved, task, corpora=resolved.corpora or corpora or ())

    # 预算：显式参数 > definition.runtime > SDK 默认
    budget_steps = max_steps if max_steps is not None else definition.runtime.max_steps
    budget_handoffs = max_handoffs if max_handoffs is not None else definition.runtime.max_handoffs

    return await run(
        settings,
        turn.registry,
        turn.prompt,
        turn.task,
        max_steps=budget_steps,
        max_handoffs=budget_handoffs if budget_handoffs is not None else 3,
        agent=definition.name,
        bus=bus,
        provider=provider,
        session_id=session_id,
        store=store,
        context_manager=context_manager,
        cognition=cognition,
        procedural_context=procedural_context,
        user_id=user_id,
        corpora=turn.corpora,
        memory_maintenance_threshold=memory_maintenance_threshold,
        procedural_maintenance_threshold=procedural_maintenance_threshold,
        cancel=cancel,
    )
