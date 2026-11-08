"""运行进度（AgentProgress + ProgressSink）。

给应用层提供「Agent 正在做什么」的实时视图：
- subagent（独立 EventBus）→ attach_progress 转发
- handoff（同一 EventBus）→ 事件自带 agent 名

只做转发，不新增打点：数据全部来自已有 hooks 事件。
见 docs/notes/SecGoferAgent/agent/progress.md。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from sec.runtime.hooks import Event, EventBus


@dataclass(frozen=True, slots=True)
class AgentProgress:
    """一条进度快照。"""

    agent: str  # Agent.name（handoff 后会变化）
    kind: str  # start / turn / tool / message / end
    detail: str = ""
    turn: int | None = None
    tool: str | None = None
    tokens: int | None = None
    timestamp: float = field(default_factory=time.time)


class ProgressSink(Protocol):
    """进度消费者（UI / CLI / 日志）。"""

    async def emit(self, progress: AgentProgress) -> None: ...


def attach_progress(bus: EventBus, *, agent: str, sink: ProgressSink) -> None:
    """把 bus 上的关键事件转成 AgentProgress 推给 sink（观测失败不影响运行）。"""

    async def _emit(progress: AgentProgress) -> None:
        try:
            await sink.emit(progress)
        except Exception:  # noqa: BLE001 — 进度展示失败不应影响 agent
            from sec.utils.logging import get_logger

            get_logger(__name__).debug("progress sink failed", exc_info=True)

    async def on_start(event: Any, context: Any) -> None:
        await _emit(AgentProgress(agent=agent, kind="start"))

    async def on_turn_start(event: Any, context: Any) -> None:
        await _emit(AgentProgress(agent=agent, kind="turn", turn=event.turn))

    async def on_tool_start(event: Any, context: Any) -> None:
        await _emit(AgentProgress(agent=agent, kind="tool", tool=event.name))

    async def on_message_end(event: Any, context: Any) -> None:
        message = event.message
        tokens = None
        usage = getattr(message, "usage", None)
        if usage is not None:
            tokens = usage.total_tokens
        text = getattr(message, "text", "") or ""
        await _emit(
            AgentProgress(
                agent=agent,
                kind="message",
                detail=text[:200],
                tokens=tokens,
            )
        )

    async def on_end(event: Any, context: Any) -> None:
        await _emit(AgentProgress(agent=agent, kind="end"))

    bus.on(Event.AGENT_START, on_start)
    bus.on(Event.TURN_START, on_turn_start)
    bus.on(Event.TOOL_EXECUTION_START, on_tool_start)
    bus.on(Event.MESSAGE_END, on_message_end)
    bus.on(Event.AGENT_END, on_end)
