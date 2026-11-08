"""语义记忆（L3）：稳定事实的存储。"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from sec.cognition.store import VectorStoreBacked
from sec.exceptions.errors import KeywordSyncError
from sec.storage.vector_store import Vector, VectorHit

MemorySource = Literal["user", "assistant"]
Confidence = Literal["high", "medium", "low"]
SemanticType = Literal[
    "preference",
    "profile",
    "fact",
    "constraint",
    "goal",
    "decision",
    "relationship",
]


@dataclass(frozen=True, slots=True)
class MemoryEntry:
    """语义记忆（事实/推断）。"""

    content: str
    type: SemanticType
    source: MemorySource = "user"  # 来源（user=显式表达 / assistant=推断）
    event_id: str | None = None  # 来源事件 ID（证据绑定，后置 EvidenceRef）
    confidence: Confidence = "high"
    subject: str | None = None  # 关于谁
    scope: str = "default"
    expires_at: float | None = None
    supersedes: tuple[str, ...] = ()  # 取代的旧记忆 ID（冲突解决记录）


@dataclass(frozen=True, slots=True)
class MemoryHit:
    """检索命中的记忆。"""

    id: str
    entry: MemoryEntry
    score: float


class SemanticStore(VectorStoreBacked):
    """语义记忆存储（基于 [[vector_store]] 底层）。

    Example:
        store = SemanticStore(create_vector_store(embedder, db, SemanticRow))
        mid = await store.add(MemoryEntry(
            content="客户 A 喜欢简短回复", type="preference", source="user", subject="客户A",
        ))
        dup = await store.find_duplicate("客户 A 喜欢简短回复", "preference", "default")
    """

    kind = "semantic"

    async def add(self, entry: MemoryEntry) -> str:
        """写入（幂等：find_duplicate 判重；向量 + BM25 同一事务，失败整体回滚）。"""
        dup = await self.find_duplicate(entry.content, entry.type, entry.scope)
        if dup is not None:
            return dup
        if self._keyword_index is not None:
            await self._keyword_index.ensure_table()
        async with self._store.session() as tx:
            doc_id = await self._store.add(
                entry.content,
                type=entry.type,
                scope=entry.scope,
                source=entry.source,
                subject=entry.subject,
                confidence=entry.confidence,
                expires_at=entry.expires_at,
                event_id=entry.event_id,
                supersedes=json.dumps(list(entry.supersedes)),
                transaction=tx,
            )
            if self._keyword_index is not None:
                await self._keyword_index.add(
                    doc_id,
                    entry.content,
                    self.kind,
                    scope=entry.scope,
                    type=entry.type,
                    source=entry.source,
                    transaction=tx,
                )
            await tx.commit()
        return doc_id

    async def find_duplicate(self, content: str, type: SemanticType, scope: str) -> str | None:
        """写入判重（固定向量余弦 > 0.95，不走进策略层）。"""
        hits = await self._store.search(content, top_k=1, type=type, scopes=(scope,))
        if hits and hits[0].score > 0.95:
            return hits[0].id
        return None

    async def search_related(
        self, content: str, type: SemanticType, scope: str
    ) -> tuple[MemoryHit, ...]:
        """写入维护的冲突检测（固定向量，不走进策略层）。"""
        hits = await self._store.search(content, top_k=5, type=type, scopes=(scope,))
        return tuple(MemoryHit(id=h.id, entry=self._to_entry(h), score=h.score) for h in hits)

    async def delete(self, memory_id: str) -> None:
        if self._keyword_index is not None:
            await self._keyword_index.ensure_table()
        async with self._store.session() as tx:
            await self._store.delete(memory_id)
            if self._keyword_index is not None:
                await self._keyword_index.delete(memory_id, transaction=tx)
            await tx.commit()

    async def search_prepared(
        self,
        entry: MemoryEntry,
        embedding: Vector,
        transaction: AsyncSession,
    ) -> tuple[MemoryHit, ...]:
        """事务内用现有向量检索（不调用 embedding 模型），供 maintain 重评估相关事实。"""
        hits = await self._store.search_by_embedding(
            embedding,
            top_k=5,
            scopes=(entry.scope,),
            type=entry.type,
            transaction=transaction,
        )
        return tuple(MemoryHit(id=h.id, entry=self._to_entry(h), score=h.score) for h in hits)

    async def add_prepared(
        self,
        entry: MemoryEntry,
        embedding: Vector,
        transaction: AsyncSession,
    ) -> str:
        """事务内写入已准备的向量 + 同步 BM25（供 maintain 的 prepare→commit 流程）。"""
        doc_id = await self._store.add_prepared(
            entry.content,
            embedding,
            transaction=transaction,
            type=entry.type,
            scope=entry.scope,
            source=entry.source,
            subject=entry.subject,
            confidence=entry.confidence,
            expires_at=entry.expires_at,
            event_id=entry.event_id,
            supersedes=json.dumps(list(entry.supersedes)),
        )
        if self._keyword_index is not None:
            try:
                await self._keyword_index.add(
                    doc_id,
                    entry.content,
                    self.kind,
                    scope=entry.scope,
                    type=entry.type,
                    source=entry.source,
                    transaction=transaction,
                )
            except Exception as exc:
                raise KeywordSyncError(
                    f"keyword index sync failed for semantic {doc_id!r}"
                ) from exc
        return doc_id

    async def expire(
        self,
        memory_id: str,
        transaction: AsyncSession | None = None,
    ) -> None:
        """标记记忆失效（supersede 时：expires_at = 现在，检索不再返回）。"""
        if transaction is None:
            await self._store.update(memory_id, expires_at=time.time())
        else:
            await self._store.update(
                memory_id,
                expires_at=time.time(),
                transaction=transaction,
            )

    @staticmethod
    def _to_entry(hit: VectorHit) -> MemoryEntry:
        meta = hit.metadata
        return MemoryEntry(
            content=hit.content,
            type=meta.get("type", "fact"),
            source=meta.get("source", "user"),
            event_id=meta.get("event_id"),
            confidence=meta.get("confidence", "high"),
            subject=meta.get("subject"),
            scope=meta.get("scope", "default"),
            expires_at=meta.get("expires_at"),
            supersedes=tuple(json.loads(meta.get("supersedes", "[]"))),
        )
