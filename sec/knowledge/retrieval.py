"""委托 KnowledgeService 执行一次有界的工作区知识检索。"""

from __future__ import annotations

from sec.knowledge.service import KnowledgeService
from sec.knowledge.types import KnowledgeQueryResult


class KnowledgeRetriever:
    """把 KnowledgeGate 提炼出的 query 交给 KnowledgeService 检索。"""

    def __init__(self, service: KnowledgeService, *, top_k: int = 5) -> None:
        if top_k < 1:
            raise ValueError("top_k must be at least 1")
        self._service = service
        self._top_k = top_k

    async def retrieve(self, query: str) -> KnowledgeQueryResult:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("retrieval query must not be empty")
        return await self._service.search(query, limit=self._top_k)
