"""情景记忆（L2）：消息索引。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from sec.cognition.store import VectorStoreBacked
from sec.storage.vector_store import Vector, VectorHit

EpisodicKind = Literal["message", "tool_call", "tool_result"]


@dataclass(frozen=True, slots=True)
class EpisodicRecord:
    """情景记忆（事件记录）。"""

    session_id: str
    entry_id: str  # 来源 [[session]] 树的节点（原始消息仍存树）
    text: str  # 可检索文本
    kind: EpisodicKind
    source: str = "user"  # 来源（user/assistant/tool）
    scope: str = "default"
    chunk_index: int = 0  # 超长消息分段的片段顺序（0 = 未分段）
    expires_at: float | None = None


@dataclass(frozen=True, slots=True)
class EpisodicHit:
    """检索命中的事件。"""

    id: str
    record: EpisodicRecord
    score: float


class EpisodicStore(VectorStoreBacked):
    """情景记忆存储（只建索引，原始消息仍存 [[session]] 树）。

    Example:
        store = EpisodicStore(create_vector_store(embedder, db, EpisodicRow))
        await store.add(EpisodicRecord(
            session_id="s1", entry_id="m1", text="用户问过退款政策", kind="message",
        ))
        hits = await store.search("退款", top_k=3, session_id="s1")   # 按会话过滤
    """

    async def add(self, record: EpisodicRecord) -> str:
        """写入事件索引，底层按用户与来源节点去重。"""
        return await self._store.add(
            record.text,
            type="episode",
            scope=record.scope,
            source=record.source,
            session_id=record.session_id,
            entry_id=record.entry_id,
            kind=record.kind,
            chunk_index=record.chunk_index,
            expires_at=record.expires_at,
        )

    async def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        session_id: str | None = None,
        scope: str | None = None,
    ) -> tuple[EpisodicHit, ...]:
        """事件检索（可按来源会话过滤）。"""
        kwargs = {}
        if scope is not None:
            kwargs["scope"] = scope
        if session_id is not None:
            kwargs["session_id"] = session_id
        hits = await self._store.search(query, top_k=top_k, **kwargs)
        return tuple(EpisodicHit(id=h.id, record=self._to_record(h), score=h.score) for h in hits)

    async def delete(self, record_id: str) -> None:
        await self._store.delete(record_id)

    async def add_prepared(
        self,
        record: EpisodicRecord,
        embedding: Vector,
        transaction: AsyncSession,
    ) -> str:
        """事务内写入已准备的向量（供 maintain 的 prepare→commit 流程）。"""
        return await self._store.add_prepared(
            record.text,
            embedding,
            transaction=transaction,
            type="episode",
            scope=record.scope,
            source=record.source,
            session_id=record.session_id,
            entry_id=record.entry_id,
            kind=record.kind,
            chunk_index=record.chunk_index,
            expires_at=record.expires_at,
        )

    @staticmethod
    def _to_record(hit: VectorHit) -> EpisodicRecord:
        meta = hit.metadata
        return EpisodicRecord(
            session_id=meta.get("session_id", ""),
            entry_id=meta.get("entry_id", ""),
            text=hit.content,
            kind=meta.get("kind", "message"),
            source=meta.get("source", "user"),
            scope=meta.get("scope", "default"),
            chunk_index=meta.get("chunk_index", 0),
            expires_at=meta.get("expires_at"),
        )
