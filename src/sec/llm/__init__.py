"""llm 包 —— 模型抽象层。

对外导出：统一协议（ModelProvider / 流式事件 / 请求选项）、OpenAI 适配器。
"""

from sec.llm.base import (
    Completed,
    ModelProvider,
    ModelRequestOptions,
    ReasoningDelta,
    StreamEvent,
    TextDelta,
    complete_from_stream,
)
from sec.llm.openai_provider import OpenAIProvider

__all__ = [
    "Completed",
    "ModelProvider",
    "ModelRequestOptions",
    "ReasoningDelta",
    "StreamEvent",
    "TextDelta",
    "complete_from_stream",
    "OpenAIProvider",
]
