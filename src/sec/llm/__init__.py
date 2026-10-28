"""llm 包 —— 模型抽象层。

对外导出：统一协议（ModelProvider / 流式事件 / 请求选项）、
OpenAI / Anthropic 适配器、Embedding（Embedder / OpenAI 兼容实现）。
"""

from sec.llm.anthropic_provider import AnthropicProvider
from sec.llm.base import (
    Completed,
    ModelProvider,
    ModelRequestOptions,
    ReasoningDelta,
    StreamEvent,
    TextDelta,
    complete_from_stream,
)
from sec.llm.embedding import Embedder, Embedding, OpenAICompatibleEmbedder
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
    "AnthropicProvider",
    "Embedder",
    "Embedding",
    "OpenAICompatibleEmbedder",
]
