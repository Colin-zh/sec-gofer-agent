"""Memory 门面：事实记忆（检索 / 整理 / 维护）+ 可选程序记忆。

同一对象可以服务多个用户；用户 scope 随操作传入，不在共享对象中保存可变状态。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, cast

from sqlalchemy import CursorResult, delete

from sec.cognition.block import PUBLIC_SCOPE
from sec.cognition.evidence import EvidenceBundle, rerank_by_source, to_bundle
from sec.cognition.memory.conflict import ConflictResolver
from sec.cognition.memory.consolidation import ConsolidationResult, MemoryConsolidator
from sec.cognition.memory.episodic import EpisodicRecord, EpisodicStore
from sec.cognition.memory.gate import MemoryGate
from sec.cognition.memory.maintenance import (
    _MAX_EPISODE_CHARS,
    MaintenanceResult,
    MaintenanceTurnResult,
    MemoryMaintenanceError,
)
from sec.cognition.memory.semantic import MemoryEntry, SemanticStore
from sec.exceptions.errors import KeywordSyncError
from sec.llm.base import ModelProvider
from sec.llm.embedding import Embedder
from sec.messages.message import AnyMessage
from sec.retrieval import Retriever, SearchFilters
from sec.session.session import Session
from sec.storage.engine import Database
from sec.storage.keyword_store import create_keyword_index
from sec.storage.models import EpisodicRow, SemanticRow
from sec.storage.session_store import SessionEntry, SessionStore
from sec.storage.vector_store import Vector, create_vector_store
from sec.utils.text import split_text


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
        backend: str | None = None,
    ) -> None:
        resolved: str = backend or getattr(db, "backend", "sqlite")
        keyword_index = create_keyword_index(db, resolved)
        self._keyword_index = keyword_index
        self._semantic = SemanticStore(
            create_vector_store(embedder, db, SemanticRow, resolved), keyword_index
        )
        self._episodic = EpisodicStore(
            create_vector_store(embedder, db, EpisodicRow, resolved), keyword_index
        )
        self._gate = MemoryGate(provider)
        # 只融合「事实记忆」的两源；知识库由 [[cognition/api]] 的 Cognition 门面
        # 加进来统一检索——Memory 不依赖 knowledge / procedural（同级组件）。
        self._retriever = Retriever.hybrid(
            [self._semantic, self._episodic], keyword_index=keyword_index
        )
        self._conflict = ConflictResolver()
        self._consolidator = MemoryConsolidator(
            provider, self._semantic, self._gate, self._conflict
        )
        self._db = db
        self._provider = provider

    # ---- 供 Cognition 门面组合用（不暴露内部可变对象，只读） ----

    @property
    def sources(self) -> tuple[Any, ...]:
        """可被 `Retriever` 消费的检索源（semantic + episodic）。"""
        return (self._semantic, self._episodic)

    @property
    def keyword_index(self) -> Any:
        """BM25 索引（Cognition 建跨源 Retriever 时复用同一个实例）。"""
        return self._keyword_index

    @property
    def gate(self) -> MemoryGate:
        """检索门控（Cognition 需要它做「要不要查」的判断）。"""
        return self._gate

    @property
    def provider(self) -> ModelProvider:
        return self._provider

    @property
    def database(self) -> Database:
        return self._db

    @staticmethod
    def _validate_scope(scope: str) -> None:
        """scope 是**用户身份**，不能是保留字（`public` 属于知识库的 ACL 空间）。

        不挡的话，`user_id="public"` 的人的私有事实会变成「所有人可见」，
        而且 BM25 并入 `public` 后会把它们混进每次跨源检索。
        """
        if not scope.strip():
            raise ValueError("memory scope must be nonempty")
        if scope == PUBLIC_SCOPE:
            raise ValueError(
                f"memory scope {PUBLIC_SCOPE!r} is reserved for knowledge ACL; use a real user id"
            )

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        *,
        scopes: tuple[str, ...],
        corpora: tuple[str, ...] | None = None,
        use_gate: bool = True,
        context: Sequence[AnyMessage] = (),
    ) -> EvidenceBundle:
        """读方向：gate 门控 → 检索策略 → 跨源融合 → 按来源加权 → 聚合为证据。

        `scopes` 必填：多租户下 `None` 等价「查所有用户」，是最危险的默认值。
        单用户/本地模式传具体身份（如 `("local",)`），不要留空。

        `context` = 最近的对话消息（含当前输入）。传给门控后它能判断「上下文
        是否已经够答」，避免只看孤零零一句时误判「不用查」。不传也能工作（门控
        退化成只看这一句）。

        `use_gate=False` 跳过门控直接检索。两种场景需要它：

        - **测试 / 教程**：门控是一次 LLM 调用，结果不确定，断言会 flaky
        - **调用方已经知道要查**（比如用户点了「搜索历史」按钮）：省一次调用
        """
        if not scopes:
            raise ValueError("memory scopes must not be empty")
        for scope in scopes:
            self._validate_scope(scope)
        if corpora is not None:
            if not corpora:
                raise ValueError("memory corpora must not be empty")
            if any(not c.strip() for c in corpora):
                raise ValueError("memory corpora must be nonempty strings")
        if use_gate:
            decision = await self._gate.decide(query, context=context)
            if not decision.retrieve:
                return EvidenceBundle(status="empty")
            search_query = decision.query
        else:
            search_query = query
        # 候选翻倍：给来源加权留出重排空间（避免 top_k 截断后无法翻盘）
        hits = await self._retriever.retrieve(
            search_query,
            top_k=top_k * 2,
            filters=SearchFilters(scopes=scopes, corpora=corpora),
        )
        if not hits:
            return EvidenceBundle(status="empty")
        hits = rerank_by_source(hits)[:top_k]
        return to_bundle(hits)

    async def list_entries(
        self,
        *,
        scopes: tuple[str, ...],
        kind: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, object]], int]:
        """**浏览**记忆（管理界面用），不是检索。

        和 `retrieve()` 的区别：那个要 query + 门控 + 融合排序，给模型看的；
        这个按 `updated_at` 倒序翻页，给人看的。

        `kind`：`"semantic"` / `"episodic"` / `None`（两者合并按时间排）。

        **`scopes` 必填**且非空 —— 和 `retrieve()` 同一个理由：
        `None` 在多租户下等价「列所有用户的记忆」。
        """
        if not scopes:
            raise ValueError("memory scopes must not be empty")
        if kind not in (None, "semantic", "episodic"):
            raise ValueError(f"unknown memory kind: {kind!r}")
        for scope in scopes:
            self._validate_scope(scope)

        stores: list[tuple[str, Any]] = []
        if kind in (None, "semantic"):
            stores.append(("semantic", self._semantic))
        if kind in (None, "episodic"):
            stores.append(("episodic", self._episodic))

        # 合并模式下不能各自 limit 再截断（会丢条目）——先各取全部再全局切片。
        # 单类型的量级是「个人记忆」，几万行以内；真要更大再加游标分页。
        rows: list[dict[str, object]] = []
        for label, store in stores:
            for row in await store.list_rows(scopes=scopes):
                rows.append({**row, "kind": label})
        rows.sort(key=lambda row: float(str(row.get("updated_at") or 0.0)), reverse=True)
        return rows[offset : offset + limit], len(rows)

    async def delete_entries(self, *, scopes: tuple[str, ...], ids: tuple[str, ...]) -> int:
        """按 id 删记忆（管理界面的「删除」）。

        语义记忆和情节记忆分表存，同一个 id 只会命中一个 —— 挨个试。
        返回实际删掉的条数。
        """
        if not scopes:
            raise ValueError("memory scopes must not be empty")
        if not ids:
            return 0
        deleted = 0
        for store in (self._semantic, self._episodic):
            for memory_id in ids:
                row = await store.list_rows(scopes=scopes, limit=10_000)
                if not any(str(item.get("id")) == memory_id for item in row):
                    continue
                await store.delete(memory_id)
                deleted += 1
        return deleted

    async def clear(self, *, scopes: tuple[str, ...]) -> int:
        """清空指定 scope 的事实记忆（返回删除条数）。

        两种真实用途：

        - **测试 / 教程**：每次从零开始，结果可复现（否则历史数据会累积）
        - **用户注销**：按 `scope=user_id` 清掉这个人的记忆

        `scopes` 必填且与 `retrieve` 一致——不给默认值，避免误清所有人。
        知识库不在清理范围（那是共享语料，用 `Knowledge` 自己的归档）。
        """
        if not scopes:
            raise ValueError("memory scopes must not be empty")
        for scope in scopes:
            self._validate_scope(scope)
        total = 0
        async with self._db.session() as session:
            for row_cls in (SemanticRow, EpisodicRow):
                result = cast(
                    "CursorResult[Any]",
                    await session.execute(delete(row_cls).where(row_cls.scope.in_(scopes))),
                )
                total += result.rowcount or 0
            await session.commit()
        # BM25 是独立表（keyword_fts），业务表删行不级联。不按 scope 清就会留下
        # 「幽灵记忆」：向量那边没了，关键词那边还能命中旧文本。
        await self._keyword_index.delete_by_scope(scopes)
        return total

    async def remember(
        self,
        messages: list[AnyMessage],
        *,
        scope: str,
    ) -> ConsolidationResult:
        """写方向：从对话提取候选，经门控/冲突写入（返回逐条明细）。"""
        self._validate_scope(scope)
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
        max_turns: int | None = None,
    ) -> MaintenanceResult:
        """把未整理的 turn 沉淀成记忆。

        `max_turns`：**单次最多补几个 turn**。关记忆很久之后重新打开会积压
        一堆待整理 turn，一次全跑完会让那一轮响应卡几十秒到几分钟 ——
        所以按批处理，剩下的留给下次（`consolidated` 标记保证不重复）。
        """
        self.validate_maintenance(store, scope)
        completed: list[MaintenanceTurnResult] = []
        stage = "source"
        end_id = None
        try:
            turns = session.unconsolidated_turns(scope)
            if max_turns is not None and max_turns > 0:
                # 只取**最早的**几个：按时间顺序补，和「重新打开后从头补」的直觉一致
                turns = turns[:max_turns]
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
