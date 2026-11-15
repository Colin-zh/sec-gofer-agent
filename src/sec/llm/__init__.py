"""llm 包 —— 模型抽象层。

对外导出：统一协议（ModelProvider / 流式事件 / 请求选项）、
OpenAI / Anthropic 适配器、Embedding 和 Jev 兼容结构化决策客户端。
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
from sec.llm.jev import JevClient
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
    "JevClient",
]
