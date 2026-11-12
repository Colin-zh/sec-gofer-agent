"""runtime 包 —— 一次运行的生命周期。

职责：解析声明依赖 → 装配 → 执行循环 → 状态 / 检查点 / 恢复。

**不持有**：Agent 声明（属 `agent/`）、认知能力（属 `cognition/`）、持久化（属 `storage/`）。

与 `agent/` 的边界：

| | `agent/` | `runtime/` |
| --- | --- | --- |
| 是什么 | 编程对象 + 纯声明 + 绑定 | 声明如何被执行 |
| 生命周期 | 长期（可持久化） | 单次运行 |
| 依赖方向 | 不导入 runtime | 导入 agent 声明 |
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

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
    from sec.runtime.assembly import AssembledRun, AssemblyError, HostResources, assemble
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
    from sec.runtime.resolver import (
        DefaultToolResolver,
        ResolveError,
        ToolResolver,
    )
    from sec.runtime.runner import RunResult, approve, deny, run, run_definition
    from sec.runtime.turn import Turn

_LAZY: dict[str, str] = {
    # 运行编排（重：llm / sqlalchemy）
    "run": "sec.runtime.runner",
    "approve": "sec.runtime.runner",
    "deny": "sec.runtime.runner",
    "RunResult": "sec.runtime.runner",
    "run_definition": "sec.runtime.runner",
    "run_loop": "sec.runtime.loop",
    # 装配与解析
    "assemble": "sec.runtime.assembly",
    "AssembledRun": "sec.runtime.assembly",
    "Turn": "sec.runtime.turn",
    "Mailbox": "sec.runtime.mailbox",
    "AssemblyError": "sec.runtime.assembly",
    "HostResources": "sec.runtime.assembly",
    "ToolResolver": "sec.runtime.resolver",
    "DefaultToolResolver": "sec.runtime.resolver",
    "ResolveError": "sec.runtime.resolver",
    # 上下文管理（重：llm + token 估算）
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
