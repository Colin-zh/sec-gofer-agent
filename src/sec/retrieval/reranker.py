"""重排器实现（协议在 types.Reranker）。"""

from __future__ import annotations

from sec.retrieval.types import SearchResult


class IdentityReranker:
    """原样返回（不重排）。"""

    async def rerank(self, query: str, result: SearchResult) -> SearchResult:
        return result


class LlmReranker:
    """后置：LLM 逐对打分重排（精确，但慢，只对 top K）。"""


class CrossEncoderReranker:
    """后置：Cross-Encoder 模型打分（比 LLM 快，比向量精确）。"""
