"""agent 包 —— Agent 编程对象、纯声明与资源绑定。

运行时（循环 / 事件 / 上下文 / 状态 / 恢复）已迁至 `sec.runtime`；
本包保留对 `Event` / `EventBus` / `Block` 等常用类型的再导出，
使 `from sec.agent import Event` 与 `from sec import Event` 继续可用。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# 再导出（保持向后兼容）：这些类型的语义归属 runtime
from sec.runtime.hooks import (
    AfterCompactEvent,
    BeforeCompactEvent,
    Block,
    CompactFailedEvent,
    Event,
    EventBus,
    HookContext,
)
from sec.runtime.plan import Plan, PlanStep
from sec.runtime.progress import AgentProgress, ProgressSink, attach_progress

if TYPE_CHECKING:
    from sec.agent.agent import Agent
    from sec.agent.bindings import AgentBindings
    from sec.agent.definition import AgentDefinition
    from sec.runtime.context import (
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
    from sec.runtime.loop import run_loop
    from sec.runtime.runner import RunResult, approve, deny, run

_LAZY: dict[str, str] = {
    # 声明（轻：无 llm 依赖）
    "Agent": "sec.agent.agent",
    "AgentDefinition": "sec.agent.definition",
    "AgentBindings": "sec.agent.bindings",
    # 运行时（重：llm / sqlalchemy）—— 路径已迁至 runtime
    "run": "sec.runtime.runner",
    "approve": "sec.runtime.runner",
    "deny": "sec.runtime.runner",
    "RunResult": "sec.runtime.runner",
    "run_loop": "sec.runtime.loop",
    "ContextManager": "sec.runtime.context",
    "ContextBudget": "sec.runtime.context",
    "PressureDecision": "sec.runtime.context",
    "TokenEstimator": "sec.runtime.context",
    "CharCountEstimator": "sec.runtime.context",
    "Summarizer": "sec.runtime.context",
    "TruncatingSummarizer": "sec.runtime.context",
    "LlmSummarizer": "sec.runtime.context",
    "SummaryResult": "sec.runtime.context",
    "CompactResult": "sec.runtime.context",
}

__all__ = [
    # 立即加载（再导出）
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
