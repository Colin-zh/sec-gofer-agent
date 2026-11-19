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

**懒加载**：顶层名字按需 import（PEP 562 `__getattr__`），
所以 `import sec.tools.tool` 不会连带加载 `sec.llm` / `sqlalchemy` 等重依赖。
`from sec import run` 仍然可用，只是真正用到时才加载 runner。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sec.agent import (
        Agent,
        AgentBindings,
        AgentDefinition,
        Block,
        Event,
        EventBus,
        Plan,
        PlanStep,
        RunResult,
        approve,
        deny,
        run,
    )
    from sec.config import Settings, configure, current_settings
    from sec.llm import ModelProvider, OpenAIProvider
    from sec.messages import Message, SessionTotals, SummaryMessage, Usage
    from sec.observability import (
        MetricsRegistry,
        TraceRecorder,
        attach,
        span,
    )
    from sec.runtime.context import (
        CharCountEstimator,
        ContextBudget,
        ContextManager,
        LlmSummarizer,
        TruncatingSummarizer,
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

_LAZY: dict[str, str] = {
    # agent 运行时（重：llm / sqlalchemy）
    "Agent": "sec.agent.agent",
    "AgentDefinition": "sec.agent.definition",
    "AgentBindings": "sec.agent.bindings",
    "run": "sec.runtime.runner",
    "run_definition": "sec.runtime.runner",
    "DefaultToolResolver": "sec.runtime.resolver",
    "approve": "sec.runtime.runner",
    "deny": "sec.runtime.runner",
    "RunResult": "sec.runtime.runner",
    "Block": "sec.runtime.hooks",
    "Event": "sec.runtime.hooks",
    "EventBus": "sec.runtime.hooks",
    "Plan": "sec.runtime.plan",
    "PlanStep": "sec.runtime.plan",
    # 上下文管理
    "ContextManager": "sec.runtime.context",
    "ContextBudget": "sec.runtime.context",
    "CharCountEstimator": "sec.runtime.context",
    "LlmSummarizer": "sec.runtime.context",
    "TruncatingSummarizer": "sec.runtime.context",
    # 配置
    "Settings": "sec.config",
    "configure": "sec.config",
    "current_settings": "sec.config",
    # 模型
    "ModelProvider": "sec.llm.base",
    "OpenAIProvider": "sec.llm.openai_provider",
    # 消息（轻）
    "Message": "sec.messages",
    "SummaryMessage": "sec.messages",
    "Usage": "sec.messages",
    "SessionTotals": "sec.messages",
    # 观测（重：metrics/tracing 依赖 agent.hooks）
    "span": "sec.observability",
    "MetricsRegistry": "sec.observability",
    "TraceRecorder": "sec.observability",
    "attach": "sec.observability",
    # 会话 / 存储
    "Session": "sec.session",
    "SessionStatus": "sec.session",
    "SessionStore": "sec.storage",
    "SessionEntry": "sec.storage",
    "SessionSnapshot": "sec.storage",
    "Database": "sec.storage",
    "create_store": "sec.storage",
    # 工具
    "tool": "sec.tools",
    "Tool": "sec.tools",
    "ToolRegistry": "sec.tools",
}

__all__ = sorted(_LAZY)

# 名字 → 模块路径（按需加载）


def __getattr__(name: str) -> Any:
    """按需加载顶层名字（首次访问后缓存到 globals）。"""
    module_path = _LAZY.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(module_path)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """让 `dir(sec)` / IDE 补全看到全部公开名字。"""
    return sorted(__all__)
