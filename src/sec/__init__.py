"""sec-agent-sdk 顶层入口。

一站式导出核心公共 API，用户可 `from sec import ...` 直接使用。

快速开始：

    from sec import Settings, run, tool, ToolRegistry

    settings = Settings.from_env()
    registry = ToolRegistry()

    @tool(read_only=True)
    def get_weather(city: str) -> str: ...

    registry.register(get_weather)
    result = await run(settings, registry, "助手", "北京几度？")
"""

from sec.agent import Block, Event, EventBus, Plan, PlanStep, RunResult, approve, deny, run
from sec.agent.context import (
    CharCountEstimator,
    ContextBudget,
    ContextManager,
    LlmSummarizer,
    TruncatingSummarizer,
)
from sec.config import Settings
from sec.llm import ModelProvider, OpenAIProvider
from sec.messages import Message, SessionTotals, SummaryMessage, Usage
from sec.observability import (
    MetricsRegistry,
    TraceRecorder,
    attach,
    attach_tracing,
    span,
)
from sec.session import Session, SessionStatus
from sec.storage import (
    Database,
    SessionEntry,
    SessionSnapshot,
    SessionStore,
    create_store,
)
from sec.tools import Tool, ToolRegistry, tool

__all__ = [
    "Settings",
    "run",
    "approve",
    "deny",
    "RunResult",
    "tool",
    "Tool",
    "ToolRegistry",
    "Message",
    "SummaryMessage",
    "Usage",
    "SessionTotals",
    "Plan",
    "PlanStep",
    "span",
    "MetricsRegistry",
    "TraceRecorder",
    "attach",
    "attach_tracing",
    "Event",
    "EventBus",
    "Block",
    "ModelProvider",
    "OpenAIProvider",
    "ContextManager",
    "ContextBudget",
    "CharCountEstimator",
    "LlmSummarizer",
    "TruncatingSummarizer",
    "Session",
    "SessionStatus",
    "SessionStore",
    "SessionEntry",
    "SessionSnapshot",
    "Database",
    "create_store",
]
