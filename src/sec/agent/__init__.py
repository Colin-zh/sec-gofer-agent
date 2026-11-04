"""agent 包 —— Agent 及其运行时。

对外导出：运行编排（run / RunResult）、主循环（run_loop）、hook（Event / EventBus / Block）、
上下文管理（ContextManager / ContextBudget / TokenEstimator / Summarizer）。
"""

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

__all__ = [
    "Block",
    "Event",
    "EventBus",
    "HookContext",
    "run_loop",
    "RunResult",
    "run",
    "approve",
    "deny",
    "ContextManager",
    "ContextBudget",
    "PressureDecision",
    "TokenEstimator",
    "CharCountEstimator",
    "Summarizer",
    "TruncatingSummarizer",
    "LlmSummarizer",
    "SummaryResult",
    "CompactResult",
    "BeforeCompactEvent",
    "AfterCompactEvent",
    "CompactFailedEvent",
    "Plan",
    "PlanStep",
    "AgentProgress",
    "ProgressSink",
    "attach_progress",
]
