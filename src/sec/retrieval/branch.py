"""召回分支：召回方式 × 源。"""

from __future__ import annotations

from sec.retrieval.types import KeywordSource, SearchHit, SearchRequest, Source


class VectorBranch:
    """向量召回分支（语义）。"""

    def __init__(self, source: Source):
        self.source = source

    async def recall(self, request: SearchRequest) -> list[SearchHit]:
        return await self.source.vector_search(request.query, request.candidate_k, request.filters)


class BM25Branch:
    """关键词召回分支（BM25），接受跨源共享的 KeywordSource（KeywordIndex）。"""

    def __init__(self, source: KeywordSource):
        self.source = source

    async def recall(self, request: SearchRequest) -> list[SearchHit]:
        return await self.source.search(request.query, request.candidate_k, request.filters)


class TimeBranch:
    """时间召回分支（最近优先，底层 SQL ORDER BY updated_at 内联）。"""

    def __init__(self, source: Source):
        self.source = source

    async def recall(self, request: SearchRequest) -> list[SearchHit]:
        return await self.source.time_search(request.candidate_k, request.filters)
