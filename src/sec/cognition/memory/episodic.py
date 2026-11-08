"""情景记忆（L2）：消息索引。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from sec.cognition.store import VectorStoreBacked
from sec.exceptions.errors import KeywordSyncError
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
    """

    kind = "episodic"

    async def add(self, record: EpisodicRecord) -> str:
        """写入事件索引（向量 + BM25 同一事务），底层按用户与来源节点去重。"""
        if self._keyword_index is not None:
            await self._keyword_index.ensure_table()
        async with self._store.session() as tx:
            doc_id = await self._store.add(
                record.text,
                type="episode",
                scope=record.scope,
                source=record.source,
                session_id=record.session_id,
                entry_id=record.entry_id,
                kind=record.kind,
                chunk_index=record.chunk_index,
                expires_at=record.expires_at,
                transaction=tx,
            )
            if self._keyword_index is not None:
                await self._keyword_index.add(
                    doc_id,
                    record.text,
                    self.kind,
                    scope=record.scope,
                    source=record.source,
                    session_id=record.session_id,
                    transaction=tx,
                )
            await tx.commit()
        return doc_id

    async def delete(self, record_id: str) -> None:
        if self._keyword_index is not None:
            await self._keyword_index.ensure_table()
        async with self._store.session() as tx:
            await self._store.delete(record_id, transaction=tx)
            if self._keyword_index is not None:
                await self._keyword_index.delete(record_id, transaction=tx)
            await tx.commit()

    async def add_prepared(
        self,
        record: EpisodicRecord,
        embedding: Vector,
        transaction: AsyncSession,
    ) -> str:
        """事务内写入已准备的向量 + 同步 BM25（供 maintain 的 prepare→commit 流程）。"""
        doc_id = await self._store.add_prepared(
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
        if self._keyword_index is not None:
            try:
                await self._keyword_index.add(
                    doc_id,
                    record.text,
                    self.kind,
                    scope=record.scope,
                    source=record.source,
                    session_id=record.session_id,
                    transaction=transaction,
                )
            except Exception as exc:
                raise KeywordSyncError(
                    f"keyword index sync failed for episodic {doc_id!r}"
                ) from exc
        return doc_id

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
