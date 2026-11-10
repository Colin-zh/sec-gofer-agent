"""tools 包 —— 工具生态。

对外导出：工具抽象（Tool / ToolSpec / ToolAnnotations / 装饰器）、执行器、注册表。
"""

from sec.tools.executor import ToolContext, ToolExecutor, current_tool_context
from sec.tools.isolated import IsolatedExecutor
from sec.tools.local import LocalExecutor
from sec.tools.registry import ToolRegistry
from sec.tools.tool import (
    Tool,
    ToolAnnotations,
    ToolExposure,
    ToolSpec,
    tool,
)

__all__ = [
    "ToolRegistry",
    "LocalExecutor",
    "IsolatedExecutor",
    "current_tool_context",
    "Tool",
    "ToolAnnotations",
    "ToolContext",
    "ToolExecutor",
    "ToolExposure",
    "ToolSpec",
    "tool",
]
