"""llm 包 —— 模型抽象层。

对外导出：统一协议（ModelProvider / 流式事件 / 请求选项）、
OpenAI / Anthropic 适配器、Embedding、Jev 兼容结构化决策客户端、Judge 判定后端。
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
from sec.llm.cache import (
    CacheBackend,
    CachedProvider,
    DiskCacheBackend,
    InMemoryCacheBackend,
    cache_key,
    with_cache,
)
from sec.llm.embedding import Embedder, Embedding, OpenAICompatibleEmbedder
from sec.llm.jev import JevClient
from sec.llm.judge import JevJudge, Judge, LLMJudge, resolve_judge
from sec.llm.openai_provider import OpenAIProvider

__all__ = [
    "AnthropicProvider",
    "CacheBackend",
    "CachedProvider",
    "Completed",
    "DiskCacheBackend",
    "Embedder",
    "Embedding",
    "JevClient",
    "JevJudge",
    "Judge",
    "LLMJudge",
    "InMemoryCacheBackend",
    "ModelProvider",
    "ModelRequestOptions",
    "OpenAICompatibleEmbedder",
    "OpenAIProvider",
    "ReasoningDelta",
    "StreamEvent",
    "TextDelta",
    "cache_key",
    "complete_from_stream",
    "resolve_judge",
    "with_cache",
]
