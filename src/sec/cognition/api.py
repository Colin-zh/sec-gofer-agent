"""记忆门面：统一入口（事实记忆 + 程序记忆）。"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from typing import Any, Literal, cast

from sec.cognition.conflict import ConflictResolver
from sec.cognition.consolidation import ConsolidationResult, MemoryConsolidator
from sec.cognition.episodic import EpisodicHit, EpisodicRecord, EpisodicStore
from sec.cognition.evidence import EvidenceBundle, EvidenceRef
from sec.cognition.gate import MemoryGate
from sec.cognition.procedural import ProceduralStore
from sec.cognition.semantic import MemoryEntry, MemoryHit, SemanticStore
from sec.exceptions.errors import KeywordSyncError, SecError
from sec.llm.base import ModelProvider
from sec.llm.embedding import Embedder
from sec.messages.message import AnyMessage
from sec.retrieval import Retriever, SearchFilters, SearchHit
from sec.session.session import Session
from sec.storage.engine import Database
from sec.storage.keyword_store import create_keyword_index
from sec.storage.models import EpisodicRow, SemanticRow
from sec.storage.session_store import SessionEntry, SessionStore
from sec.storage.vector_store import Vector, create_vector_store
from sec.utils.text import split_text

_MAX_EPISODE_CHARS = 8000  # 超长消息分段阈值（字符，约 4000 token，对齐 embedding 输入上限）


@dataclass(frozen=True, slots=True)
class MaintenanceTurnResult:
    """单个完整 turn 已提交的索引和整理明细。"""

    start_entry_id: str
    end_entry_id: str
    indexed: int
    consolidation: ConsolidationResult


@dataclass(frozen=True, slots=True)
class MaintenanceResult:
    """本次维护的来源范围、已提交结果与显式失败信息。"""

    session_id: str
    scope: str
    turns: tuple[MaintenanceTurnResult, ...] = ()
    status: Literal["ok", "failed"] = "ok"
    failed_entry_id: str | None = None
    stage: str | None = None
    error: str | None = None


class MemoryMaintenanceError(SecError):
    """维护中止；result 保留此前成功提交的 turn，cause 保留原异常。"""

    def __init__(self, result: MaintenanceResult) -> None:
        self.result = result
        super().__init__(result.error)


class Memory:
    """记忆统一门面：事实记忆（检索/整理/维护）+ 程序记忆（可选）。

    Example:
        memory = Memory(embedder, db, provider, procedural=procedural_store)
        evidence = await memory.retrieve("客户偏好", top_k=5)          # 事实记忆：读
        result = await memory.remember([Message.user("我喜欢简短")])   # 事实记忆：写
        result = await memory.maintain(session, store, scope="alice")  # 事实记忆：维护
        snapshot = await memory.procedural.load(context)               # 程序记忆（可选）
    """

    def __init__(
        self,
        embedder: Embedder,
        db: Database,
        provider: ModelProvider,
        *,
        backend: str = "sqlite",
        procedural: ProceduralStore | None = None,
        knowledge: Any | None = None,
        source_weights: dict[str, float] | None = None,
    ) -> None:
        keyword_index = create_keyword_index(db, backend)
        self._keyword_index = keyword_index
        semantic = SemanticStore(
            create_vector_store(embedder, db, SemanticRow, backend), keyword_index
        )
        episodic = EpisodicStore(
            create_vector_store(embedder, db, EpisodicRow, backend), keyword_index
        )
        self._gate = MemoryGate(provider)
        sources: list[Any] = [semantic, episodic]
        if knowledge is not None:
            sources.append(knowledge)
        self._retriever = Retriever.hybrid(sources, keyword_index=keyword_index)
        self._semantic = semantic
        self._conflict = ConflictResolver()
        self._consolidator = MemoryConsolidator(provider, semantic, self._gate, self._conflict)
        self._episodic = episodic
        self._db = db
        self._procedural = procedural
        self._knowledge = knowledge
        # 来源权重：知识库默认略高于个人记忆（制度优先于偏好），可覆盖
        self._source_weights = {"knowledge": 1.5, **(source_weights or {})}

    @property
    def procedural(self) -> ProceduralStore | None:
        """程序记忆（可选，未传入时 None）。"""
        return self._procedural

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        *,
        scopes: tuple[str, ...],
        corpus: str | None = None,
    ) -> EvidenceBundle:
        """读方向：gate 门控 → 检索策略 → 跨源融合 → 按来源加权 → 聚合为证据。

        `scopes` 必填：多租户下 `None` 等价「查所有用户」，是最危险的默认值。
        单用户/本地模式传具体身份（如 `("local",)`），不要留空。
        """
        if not scopes:
            raise ValueError("memory scopes must not be empty")
        if any(not s.strip() for s in scopes):
            raise ValueError("memory scopes must be nonempty strings")
        decision = await self._gate.decide(query)
        if not decision.retrieve:
            return EvidenceBundle(status="empty")
        # 候选翻倍：给来源加权留出重排空间（避免 top_k 截断后无法翻盘）
        hits = await self._retriever.retrieve(
            decision.query,
            top_k=top_k * 2,
            filters=SearchFilters(scopes=scopes, corpus=corpus),
        )
        if not hits:
            return EvidenceBundle(status="empty")
        hits = _rerank_by_source(hits, self._source_weights)[:top_k]
        return _to_bundle(hits)

    async def remember(
        self,
        messages: list[AnyMessage],
        *,
        scope: str,
    ) -> ConsolidationResult:
        """写方向：从对话提取候选，经门控/冲突写入（返回逐条明细）。"""
        if not scope.strip():
            raise ValueError("memory scope must be nonempty")
        return await self._consolidator.consolidate(messages, scope=scope)

    def validate_maintenance(self, store: SessionStore, scope: str) -> None:
        if not scope.strip():
            raise ValueError("memory scope must be nonempty")
        if store.database is not self._db:
            raise ValueError("memory maintenance requires the same Database as SessionStore")

    async def maintain(
        self,
        session: Session,
        store: SessionStore,
        *,
        scope: str,
    ) -> MaintenanceResult:
        self.validate_maintenance(store, scope)
        completed: list[MaintenanceTurnResult] = []
        stage = "source"
        end_id = None
        try:
            turns = session.unconsolidated_turns(scope)
            await self._validate_persisted(session, store, turns)
            for turn in turns:
                end = turn[-1]
                end_id = end.id
                stage = "prepare"
                records, prepared = await self._prepare_turn(session.id, turn, scope, end.id)
                stage = "commit"
                completed.append(
                    await self._commit_turn(
                        session, store, end, scope, turn[0].id, records, prepared
                    )
                )
        except Exception as exc:
            if isinstance(exc, KeywordSyncError):
                stage = "keyword"
                logging.warning("memory keyword sync failed: %s", exc)
            raise MemoryMaintenanceError(
                MaintenanceResult(
                    session.id,
                    scope,
                    tuple(completed),
                    "failed",
                    end_id,
                    stage,
                    str(exc),
                )
            ) from exc
        return MaintenanceResult(session.id, scope, tuple(completed))

    async def _validate_persisted(
        self,
        session: Session,
        store: SessionStore,
        turns: tuple[tuple[SessionEntry, ...], ...],
    ) -> None:
        """校验维护来源与持久化会话一致（版本 + 节点）。"""
        snapshot = await store.load(session.id)
        if (
            snapshot is None
            or snapshot.version != session.version
            or snapshot.active_leaf_id != session.active_leaf_id
        ):
            raise ValueError("maintenance Session is not the persisted current version")
        persisted = {e.id: e for e in snapshot.entries}
        if any(persisted.get(e.id) != e for turn in turns for e in turn):
            raise ValueError("maintenance sources do not match persisted entries")

    async def _prepare_turn(
        self,
        session_id: str,
        turn: tuple[SessionEntry, ...],
        scope: str,
        end_id: str,
    ) -> tuple[list[tuple[EpisodicRecord, Vector]], tuple[tuple[MemoryEntry, Vector], ...]]:
        """事务外准备：构建 Episodic 表示（超长分段）+ 预计算向量 + 提取语义候选。"""
        records: list[tuple[EpisodicRecord, Vector]] = []
        for entry in turn:
            message = entry.message
            text = message.text
            if message.tool_uses:
                text += "\n" + "\n".join(f"{t.name}: {t.arguments}" for t in message.tool_uses)
            if not text.strip():
                continue
            # 超长消息分段：保留 entry_id（父级关联）+ chunk_index（片段顺序）
            for chunk_index, chunk in enumerate(split_text(text, _MAX_EPISODE_CHARS)):
                record = EpisodicRecord(
                    session_id=session_id,
                    entry_id=entry.id,
                    text=chunk,
                    kind="message",
                    source=message.role,
                    scope=scope,
                    chunk_index=chunk_index,
                )
                records.append((record, await self._episodic.prepare(record.text)))
        prepared = await self._consolidator.prepare(
            [e.message for e in turn], scope=scope, event_id=end_id
        )
        return records, prepared

    async def _commit_turn(
        self,
        session: Session,
        store: SessionStore,
        end: SessionEntry,
        scope: str,
        start_entry_id: str,
        records: list[tuple[EpisodicRecord, Vector]],
        prepared: tuple[tuple[MemoryEntry, Vector], ...],
    ) -> MaintenanceTurnResult:
        """事务提交：更新覆盖标记 + 写 Episodic + 写 Semantic，提交后同步内存。"""
        marker = {**end.message.metadata["sec.turn"], "consolidated": True, "scope": scope}
        metadata = {**end.message.metadata, "sec.turn": marker}
        if self._keyword_index is not None:
            await self._keyword_index.ensure_table()
        async with self._db.session() as transaction:
            version = await store.update_metadata(
                session.id,
                session.version,
                end.id,
                metadata,
                transaction=transaction,
                expected_metadata=end.message.metadata,
            )
            for record, embedding in records:
                await self._episodic.add_prepared(record, embedding, transaction)
            result = await self._consolidator.commit(prepared, transaction)
            await transaction.commit()
        session.version = version
        session.entries[end.id] = replace(end, message=replace(end.message, metadata=metadata))
        return MaintenanceTurnResult(start_entry_id, end.id, len(records), result)


_SOURCE_WEIGHTS_DEFAULT: dict[str, float] = {}


def _rerank_by_source(hits: list[SearchHit], weights: dict[str, float]) -> list[SearchHit]:
    """按来源加权重排：score × weight（知识库默认 1.5，制度优先于个人偏好）。"""
    if not weights:
        return hits
    return sorted(
        hits,
        key=lambda h: h.score * weights.get(h.source_kind, 1.0),
        reverse=True,
    )


def _to_bundle(hits: list[SearchHit]) -> EvidenceBundle:
    """把跨源融合的 SearchHit 转回证据分组（knowledge 单独一组，不混进记忆）。"""
    semantic_memories = tuple(
        MemoryHit(id=h.id, entry=_to_memory_entry(h), score=h.score)
        for h in hits
        if h.source_kind == "semantic"
    )
    episodic_records = tuple(
        EpisodicHit(id=h.id, record=_to_episodic_record(h), score=h.score)
        for h in hits
        if h.source_kind == "episodic"
    )
    refs = tuple(
        EvidenceRef(
            source_kind=cast(Any, h.source_kind),
            source_id=h.id,
            content=h.content,
            score=h.score,
            source_version=h.metadata.get("document_version"),
            locator=h.metadata.get("locator"),
        )
        for h in hits
    )
    return EvidenceBundle(
        status="ok",
        knowledge=tuple(r for r in refs if r.source_kind == "knowledge"),
        semantic_memories=semantic_memories,
        episodic_records=episodic_records,
        refs=refs,
    )


def _to_memory_entry(h: SearchHit) -> MemoryEntry:
    m = h.metadata
    return MemoryEntry(
        content=h.content,
        type=m.get("type", "fact"),
        source=m.get("source", "user"),
        event_id=m.get("event_id"),
        confidence=m.get("confidence", "high"),
        subject=m.get("subject"),
        scope=m.get("scope", "default"),
        expires_at=m.get("expires_at"),
        supersedes=tuple(json.loads(m.get("supersedes", "[]"))),
    )


def _to_episodic_record(h: SearchHit) -> EpisodicRecord:
    m = h.metadata
    return EpisodicRecord(
        session_id=m.get("session_id", ""),
        entry_id=m.get("entry_id", ""),
        text=h.content,
        kind=m.get("kind", "message"),
        source=m.get("source", "user"),
        scope=m.get("scope", "default"),
        chunk_index=m.get("chunk_index", 0),
        expires_at=m.get("expires_at"),
    )
