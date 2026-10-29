"""语义记忆（L3）：稳定事实的存储。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sec.storage.vector_store import VectorHit, VectorStore

MemoryOrigin = Literal["user", "assistant"]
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
    origin: MemoryOrigin
    confidence: Confidence = "high"
    subject: str | None = None  # 关于谁
    scope: str = "default"
    expires_at: float | None = None


@dataclass(frozen=True, slots=True)
class MemoryHit:
    """检索命中的记忆。"""

    id: str
    entry: MemoryEntry
    score: float


class SemanticStore:
    """语义记忆存储（基于 [[vector_store]] 底层）。"""

    def __init__(self, vector_store: VectorStore) -> None:
        self._store = vector_store

    async def add(self, entry: MemoryEntry) -> str:
        """写入（幂等：同 type+scope 相似度 > 0.95 视为重复，返回既有 id）。"""
        hits = await self._store.search(entry.content, top_k=1, type=entry.type, scope=entry.scope)
        if hits and hits[0].score > 0.95:
            return hits[0].id
        return await self._store.add(
            entry.content,
            type=entry.type,
            scope=entry.scope,
            origin=entry.origin,
            subject=entry.subject,
            confidence=entry.confidence,
            expires_at=entry.expires_at,
        )

    async def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        scope: str | None = None,
        type: SemanticType | None = None,
    ) -> tuple[MemoryHit, ...]:
        """语义检索（可按 scope/type 过滤）。"""
        hits = await self._store.search(query, top_k=top_k, scope=scope, type=type)
        return tuple(MemoryHit(id=h.id, entry=self._to_entry(h), score=h.score) for h in hits)

    async def delete(self, memory_id: str) -> None:
        await self._store.delete(memory_id)

    @staticmethod
    def _to_entry(hit: VectorHit) -> MemoryEntry:
        meta = hit.metadata
        return MemoryEntry(
            content=hit.content,
            type=meta.get("type", "fact"),
            origin=meta.get("origin", "user"),
            confidence=meta.get("confidence", "high"),
            subject=meta.get("subject"),
            scope=meta.get("scope", "default"),
            expires_at=meta.get("expires_at"),
        )
