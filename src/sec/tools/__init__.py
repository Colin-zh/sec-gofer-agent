"""tools 包 —— 工具生态。

对外导出：工具抽象（Tool / ToolSpec / ToolAnnotations / 装饰器）、执行器、注册表。
"""

from sec.tools.registry import ToolRegistry
from sec.tools.tool import (
    LocalExecutor,
    Tool,
    ToolAnnotations,
    ToolContext,
    ToolExecutor,
    ToolExposure,
    ToolSpec,
    tool,
)

__all__ = [
    "ToolRegistry",
    "LocalExecutor",
    "Tool",
    "ToolAnnotations",
    "ToolContext",
    "ToolExecutor",
    "ToolExposure",
    "ToolSpec",
    "tool",
]
