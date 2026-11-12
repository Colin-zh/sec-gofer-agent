"""向量存储支持的 store 基类：收敛通用准备逻辑 + 只读检索源能力。"""

from __future__ import annotations

from typing import Any

from sec.retrieval.types import SearchFilters, SearchHit
from sec.storage.keyword_store import KeywordIndex
from sec.storage.vector_store import Vector, VectorStore


class VectorStoreBacked:
    """基于 VectorStore 的 store 基类（semantic/episodic/knowledge 复用）。

    写方向：prepare / add_prepared（子类实现 add，含 keyword_index 同步）；
    读方向：实现检索源协议（vector_search / keyword_search / time_search），kind 由子类声明。
    """

    kind: str = ""

    def __init__(
        self, vector_store: VectorStore, keyword_index: KeywordIndex | None = None
    ) -> None:
        self._store = vector_store
        self._keyword_index = keyword_index

    async def prepare(self, content: str) -> Vector:
        """预计算向量（事务外，供 add_prepared 复用，避免重复 embed）。"""
        return await self._store.prepare(content)

    def session(self) -> Any:
        """返回底层数据库会话（供 add 包「向量 + BM25」同一事务）。"""
        return self._store.session()

    async def vector_search(
        self, query: str, top_k: int, filters: SearchFilters
    ) -> list[SearchHit]:
        """只读向量召回（Source 协议），过滤进召回（SQL WHERE）。"""
        hits = await self._store.search(
            query,
            top_k=top_k,
            scopes=filters.scopes,
            type=filters.type,
            source=filters.source,
            session_id=filters.session_id,
            corpora=filters.corpora,
            document_id=filters.document_id,
        )
        return [
            SearchHit(
                id=h.id,
                content=h.content,
                score=h.score,
                score_type="cosine",
                source_kind=self.kind,
                metadata=dict(h.metadata),
            )
            for h in hits
        ]

    async def keyword_search(
        self, query: str, top_k: int, filters: SearchFilters
    ) -> list[SearchHit]:
        """BM25 关键词召回（委托 keyword_index，未注入时返回空）。"""
        if self._keyword_index is None:
            return []
        return await self._keyword_index.search(query, top_k, filters)

    async def time_search(self, top_k: int, filters: SearchFilters) -> list[SearchHit]:
        """时间召回（ORDER BY updated_at DESC，score=0 纯排名）。"""
        hits = await self._store.recent(
            top_k,
            scopes=filters.scopes,
            type=filters.type,
            source=filters.source,
            session_id=filters.session_id,
            corpora=filters.corpora,
            document_id=filters.document_id,
        )
        return [
            SearchHit(
                id=h.id,
                content=h.content,
                score=0.0,
                score_type="time",
                source_kind=self.kind,
                metadata=dict(h.metadata),
            )
            for h in hits
        ]

    async def list_rows(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        **filters: object,
    ) -> list[dict[str, object]]:
        """浏览（管理界面）：转给底层 `VectorStore.list_rows`。"""
        return await self._store.list_rows(limit=limit, offset=offset, **filters)  # type: ignore[arg-type]

    async def count_rows(self, **filters: object) -> int:
        return await self._store.count_rows(**filters)  # type: ignore[arg-type]

    def as_source(self) -> VectorStoreBacked:
        """只读检索源句柄（不含 add/delete，写入仍走本对象）。"""
        return self
