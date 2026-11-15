"""工具分派：一次 assistant 消息里的所有 `tool_use` → 完整的 `tool_result` 表。

**核心不变量**（本模块存在的理由）：

> 返回的 `DispatchOutcome.results` 数量 == `assistant.tool_uses` 数量，按原顺序。

只要这条成立，`loop` 就不需要在每个 `except` 分支里手工重建整张表
（历史上交接 / 取消 / 预检取消三处各写了一遍，共约 81 行）。

三种中断的填法：

| 情况 | 已执行的 | 未执行的 |
| --- | --- | --- |
| 正常 | 真实结果 | —（不会有未执行） |
| 交接 | 真实结果 | transfer 本身 → 确认文本；其余 → `cancelled (handoff to X)` |
| 取消 | 真实结果 | `cancelled` |
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from sec.messages.content import ToolResultContent, ToolUseContent
from sec.messages.message import AssistantMessage, Message, ToolResultMessage
from sec.runtime.hooks import Block, Event, EventBus, bind_current_tool
from sec.runtime.signals import ApprovalSignal, HandoffRequest, HandoffSignal
from sec.tools.executor import ToolContext
from sec.tools.registry import ToolRegistry
from sec.tools.tool import Tool

__all__ = ["DispatchOutcome", "dispatch_tools"]


@dataclass(frozen=True, slots=True)
class DispatchOutcome:
    """一次工具分派的**完整**产物。"""

    results: tuple[ToolResultMessage, ...]
    """与 `assistant.tool_uses` 同序同数量。"""

    handoff: HandoffRequest | None = None
    """非空表示交接中断了本次分派（`results` 里已含交接确认 + 其余 cancelled）。"""

    suspended: bool = False
    """有工具在等人工审批（`ask`）——`results` 里**不含**它们，树暂时不完整。

    `approve()` / `deny()` 补写结果后才完整。这是唯一允许的「不完整」状态。
    """


async def dispatch_tools(
    bus: EventBus,
    registry: ToolRegistry,
    assistant: AssistantMessage,
    *,
    cancel: Any = None,
) -> DispatchOutcome:
    """执行 assistant 要求的全部工具，返回完整的 tool_result 表。"""
    ordered_ids, blocked, prepared, suspended = await _prepare(bus, registry, assistant)

    executed: dict[str, ToolResultContent] = {}
    handoff: HandoffRequest | None = None

    async def run_one(
        tool_use: ToolUseContent, tool: Tool, arguments: dict[str, Any]
    ) -> tuple[str, ToolResultContent]:
        await bus.dispatch(
            Event.tool_execution_start(
                tool_use_id=tool_use.id, name=tool_use.name, arguments=arguments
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
        return tool_use.id, (decision if decision is not None else result)

    parallel_items = [x for x in prepared if x[1].annotations.read_only]
    serial_items = [x for x in prepared if not x[1].annotations.read_only]

    if parallel_items:
        for tu_id, result in await asyncio.gather(
            *[run_one(tu, tool, args) for tu, tool, args in parallel_items]
        ):
            executed[tu_id] = result

    try:
        for tu, tool, args in serial_items:
            try:
                tu_id, result = await run_one(tu, tool, args)
                executed[tu_id] = result
            except ApprovalSignal as signal:
                # 子 run（as_tool）命中 HITL：挂起当前委派工具，把子 pending
                # 上抛到父 session（主会话可见、可审批）。
                suspended.add(tu.id)
                await _surface_subapproval(bus, tu, signal)
    except HandoffSignal as signal:
        handoff = signal.request

    results = _fill(assistant, ordered_ids, blocked, executed, handoff, suspended)
    if handoff is not None:
        await _announce_handoff(bus, assistant, handoff, executed, blocked)

    return DispatchOutcome(results=tuple(results), handoff=handoff, suspended=bool(suspended))


async def _surface_subapproval(
    bus: EventBus, tool_use: ToolUseContent, signal: ApprovalSignal
) -> None:
    """把子 run 的 pending 改写进父 session（父委派工具挂起，主会话可见）。"""
    from sec.session.state import PendingApproval, SessionStatus

    session = bus.context.session
    store = bus.context.store
    if session is None or store is None:
        return
    for sub in signal.pending:
        session.pending_approval = tuple(session.pending_approval) + (
            PendingApproval(
                tool_use_id=tool_use.id,  # 父委派工具的 id
                name=sub.name,
                arguments=sub.arguments,
                suggestion=getattr(sub, "suggestion", None),
                sub_session_id=signal.sub_session_id,
                sub_tool_use_id=sub.tool_use_id,
                sub_agent=signal.sub_agent,
            ),
        )
    session.transition(SessionStatus.WAITING_INPUT)
    await store.set_pending_approval(session.id, session.pending_approval)
    await store.update_status(session.id, str(session.status))
    # 父委派工具也发一个 tool_execution_end，前端工具步骤不会一直「执行中」
    await bus.dispatch(
        Event.tool_execution_end(
            tool_use_id=tool_use.id,
            is_error=False,
            name=tool_use.name,
            result_preview=f"[子 agent {signal.sub_agent} 待审批]",
        )
    )


async def _prepare(
    bus: EventBus,
    registry: ToolRegistry,
    assistant: AssistantMessage,
) -> tuple[
    list[str],
    dict[str, ToolResultMessage],
    list[tuple[ToolUseContent, Tool, Any]],
    set[str],
]:
    """准备阶段：派发 `ToolCall`（block / 替换参数），筛出可执行项。"""
    ordered_ids: list[str] = []
    blocked: dict[str, ToolResultMessage] = {}
    prepared: list[tuple[ToolUseContent, Tool, Any]] = []
    suspended: set[str] = set()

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
            if decision.suspended:
                # 等人工审批：不写结果，由 approve/deny 补
                suspended.add(tool_use.id)
            else:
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

    return ordered_ids, blocked, prepared, suspended


def _fill(
    assistant: AssistantMessage,
    ordered_ids: list[str],
    blocked: dict[str, ToolResultMessage],
    executed: dict[str, ToolResultContent],
    handoff: HandoffRequest | None,
    suspended: set[str] | None = None,
) -> list[ToolResultMessage]:
    """按原顺序回填。

    `suspended` 的 tool_use **跳过**——它们等 `approve()` / `deny()` 补结果。
    这是唯一允许「results 数量 < tool_uses 数量」的情况。
    """
    results: list[ToolResultMessage] = []
    for tu_id in ordered_ids:
        if suspended and tu_id in suspended:
            continue
        if tu_id in blocked:
            results.append(blocked[tu_id])
        elif tu_id in executed:
            results.append(ToolResultMessage(content=(executed[tu_id],)))
        elif handoff is not None and tu_id == handoff.tool_use_id:
            results.append(Message.tool(tu_id, f"[handoff to {handoff.to_agent}] {handoff.task}"))
        elif handoff is not None:
            results.append(
                Message.tool(tu_id, f"cancelled (handoff to {handoff.to_agent})", is_error=True)
            )
        else:
            results.append(Message.tool(tu_id, "cancelled", is_error=True))
    return results


async def _announce_handoff(
    bus: EventBus,
    assistant: AssistantMessage,
    handoff: HandoffRequest,
    executed: dict[str, ToolResultContent],
    blocked: dict[str, ToolResultMessage],
) -> None:
    """补发 `tool_execution_end`（transfer 本身 + 没轮到的工具）。

    已执行的工具在 `run_one` 里发过了，这里不重复。
    """
    for tool_use in assistant.tool_uses:
        if tool_use.id in executed:
            continue
        if tool_use.id in blocked:
            continue
        is_transfer = tool_use.id == handoff.tool_use_id
        text = (
            f"[handoff to {handoff.to_agent}] {handoff.task}"
            if is_transfer
            else f"cancelled (handoff to {handoff.to_agent})"
        )
        await bus.dispatch(
            Event.tool_execution_end(
                tool_use_id=tool_use.id,
                is_error=not is_transfer,
                name=tool_use.name,
                result_preview=text[:300],
            )
        )
