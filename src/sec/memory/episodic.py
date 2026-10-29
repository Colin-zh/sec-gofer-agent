"""情景记忆（L2）：消息索引。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sec.storage.vector_store import VectorHit, VectorStore

EpisodicKind = Literal["message", "tool_call", "tool_result"]


@dataclass(frozen=True, slots=True)
class EpisodicRecord:
    """情景记忆（事件记录）。"""

    session_id: str
    entry_id: str  # 来源 [[session]] 树的节点（原始消息仍存树）
    text: str  # 可检索文本
    kind: EpisodicKind
    origin: str = "user"
    scope: str = "default"
    expires_at: float | None = None


@dataclass(frozen=True, slots=True)
class EpisodicHit:
    """检索命中的事件。"""

    id: str
    record: EpisodicRecord
    score: float


class EpisodicStore:
    """情景记忆存储（只建索引，原始消息仍存 [[session]] 树）。"""

    def __init__(self, vector_store: VectorStore) -> None:
        self._store = vector_store

    async def add(self, record: EpisodicRecord) -> str:
        """写入事件索引（append-only，无幂等去重）。"""
        return await self._store.add(
            record.text,
            type="episode",
            scope=record.scope,
            origin=record.origin,
            session_id=record.session_id,
            entry_id=record.entry_id,
            kind=record.kind,
            expires_at=record.expires_at,
        )

    async def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        session_id: str | None = None,
    ) -> tuple[EpisodicHit, ...]:
        """事件检索（可按来源会话过滤）。"""
        hits = await self._store.search(query, top_k=top_k)
        if session_id is not None:
            hits = [h for h in hits if h.metadata.get("session_id") == session_id]
        return tuple(
            EpisodicHit(id=h.id, record=self._to_record(h), score=h.score) for h in hits[:top_k]
        )

    async def delete(self, record_id: str) -> None:
        await self._store.delete(record_id)

    @staticmethod
    def _to_record(hit: VectorHit) -> EpisodicRecord:
        meta = hit.metadata
        return EpisodicRecord(
            session_id=meta.get("session_id", ""),
            entry_id=meta.get("entry_id", ""),
            text=hit.content,
            kind=meta.get("kind", "message"),
            origin=meta.get("origin", "user"),
            scope=meta.get("scope", "default"),
            expires_at=meta.get("expires_at"),
        )
