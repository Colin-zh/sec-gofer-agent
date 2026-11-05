"""agent 包 —— Agent 及其运行时。

对外导出：运行编排（run / RunResult）、主循环（run_loop）、hook（Event / EventBus / Block）、
上下文管理（ContextManager / ContextBudget / TokenEstimator / Summarizer）。

**懒加载**：`Event` / `EventBus` / `Block` / `Plan` / progress 这类轻量导出立即加载；
`run` / `run_loop` / `ContextManager` 走 `__getattr__` 延迟加载（依赖 llm / sqlalchemy）。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from sec.agent.hooks import (
    AfterCompactEvent,
    BeforeCompactEvent,
    Block,
    CompactFailedEvent,
    Event,
    EventBus,
    HookContext,
)
from sec.agent.plan import Plan, PlanStep
from sec.agent.progress import AgentProgress, ProgressSink, attach_progress

if TYPE_CHECKING:
    from sec.agent.agent import Agent
    from sec.agent.context import (
        CharCountEstimator,
        CompactResult,
        ContextBudget,
        ContextManager,
        LlmSummarizer,
        PressureDecision,
        Summarizer,
        SummaryResult,
        TokenEstimator,
        TruncatingSummarizer,
    )
    from sec.agent.hooks import (
        AfterCompactEvent,
        BeforeCompactEvent,
        Block,
        CompactFailedEvent,
        Event,
        EventBus,
        HookContext,
    )
    from sec.agent.loop import run_loop
    from sec.agent.plan import Plan, PlanStep
    from sec.agent.progress import AgentProgress, ProgressSink, attach_progress
    from sec.agent.runner import RunResult, approve, deny, run

_LAZY: dict[str, str] = {
    # 名片（依赖 runner → llm）
    "Agent": "sec.agent.agent",
    # 运行时（重：llm / sqlalchemy）
    "run": "sec.agent.runner",
    "approve": "sec.agent.runner",
    "deny": "sec.agent.runner",
    "RunResult": "sec.agent.runner",
    "run_loop": "sec.agent.loop",
    # 上下文管理（重：llm + token 估算）
    "ContextManager": "sec.agent.context",
    "ContextBudget": "sec.agent.context",
    "PressureDecision": "sec.agent.context",
    "TokenEstimator": "sec.agent.context",
    "CharCountEstimator": "sec.agent.context",
    "Summarizer": "sec.agent.context",
    "TruncatingSummarizer": "sec.agent.context",
    "LlmSummarizer": "sec.agent.context",
    "SummaryResult": "sec.agent.context",
    "CompactResult": "sec.agent.context",
}


__all__ = [
    # 立即加载
    "Block",
    "Event",
    "EventBus",
    "HookContext",
    "BeforeCompactEvent",
    "AfterCompactEvent",
    "CompactFailedEvent",
    "Plan",
    "PlanStep",
    "AgentProgress",
    "ProgressSink",
    "attach_progress",
    # 懒加载
    *sorted(_LAZY),
]


def __getattr__(name: str) -> Any:
    """按需加载（首次访问后缓存到 globals）。"""
    module_path = _LAZY.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(module_path)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(__all__)
