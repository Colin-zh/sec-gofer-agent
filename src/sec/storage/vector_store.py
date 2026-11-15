"""向量存储。

VectorStore 协议 + SQLite 实现（暴力余弦，Python 内建点积）+ 工厂。
后置：pgvector（HNSW 索引，数据量大时切换，接口不变）。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy import Float, delete, or_, select, text
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from sec.llm.embedding import Embedder
from sec.observability.tracing import span
from sec.storage.engine import Database
from sec.utils.id import new_id

type Vector = tuple[float, ...]


@dataclass(frozen=True, slots=True)
class VectorHit:
    """检索命中结果。"""

    id: str
    content: str
    score: float  # 余弦相似度（归一化后点积即余弦）
    metadata: dict[str, Any] = field(default_factory=dict)  # 差异字段（source/subject/...）


class VectorStore(Protocol):
    """底层向量检索协议（记忆/知识库共用，多实现可插拔）。"""

    async def prepare(self, content: str) -> Vector: ...

    async def add_prepared(
        self,
        content: str,
        embedding: Vector,
        *,
        transaction: AsyncSession,
        type: str,
        scope: str = "default",
        expires_at: float | None = None,
        **extra: Any,
    ) -> str: ...

    async def add(
        self,
        content: str,
        *,
        type: str,
        scope: str = "default",
        expires_at: float | None = None,
        transaction: AsyncSession | None = None,
        **extra: Any,
    ) -> str: ...

    def session(self) -> Any:
        """返回底层数据库会话上下文（供调用方包「向量+BM25」同一事务）。"""
        ...

    async def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        type: str | None = None,
        scopes: tuple[str, ...] | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> list[VectorHit]: ...

    async def search_by_embedding(
        self,
        embedding: Vector,
        top_k: int = 5,
        *,
        scopes: tuple[str, ...] | None = None,
        type: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> list[VectorHit]: ...

    async def recent(
        self,
        top_k: int = 5,
        *,
        type: str | None = None,
        scopes: tuple[str, ...] | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> list[VectorHit]: ...

    async def delete(self, vector_id: str, transaction: AsyncSession | None = None) -> None: ...

    async def list_rows(
        self,
        *,
        type: str | None = None,
        scopes: tuple[str, ...] | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
        transaction: AsyncSession | None = None,
    ) -> list[dict[str, Any]]:
        """**浏览**（不是检索）：按 `updated_at` 倒序分页。

        和 `recent()` 的区别：`recent` 是「时间召回」（算 score、有 top_k 语义），
        这个是「管理界面翻页」（要 offset 和总数）。
        """
        ...

    async def count_rows(
        self,
        *,
        type: str | None = None,
        scopes: tuple[str, ...] | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> int: ...

    async def update(
        self, vector_id: str, *, transaction: AsyncSession | None = None, **fields: Any
    ) -> None: ...


async def _validate_transaction(db: Database, transaction: AsyncSession) -> None:
    """拒绝其他数据库的会话，避免维护操作跨库部分成功。"""
    async with db.session() as owned:
        if transaction.get_bind() is not owned.get_bind():
            raise ValueError("transaction belongs to a different Database")


def _normalize(vec: Vector) -> Vector:
    """向量归一化（余弦检索前置）。"""
    norm = sum(x * x for x in vec) ** 0.5
    if norm == 0:
        return tuple(vec)
    return tuple(x / norm for x in vec)


def _dot(a: Vector, b: Vector) -> float:
    """点积（归一化向量 = 余弦）。"""
    return sum(x * y for x, y in zip(a, b, strict=False))


class SqliteVectorStore:
    """SQLite 实现：暴力余弦 + Python 内建点积（数据量小够用）。"""

    def __init__(self, embedder: Embedder, db: Database, row_cls: type) -> None:
        self._embedder = embedder
        self._db = db
        self._table = row_cls.__table__

    async def prepare(self, content: str) -> Vector:
        # embedding 调用**不产生 `model_call` 事件**（那是 LLM 的），
        # 不打点的话记忆写入那段在 trace 里是纯空白。
        #
        # `kind="maintenance"` 是**有意的近似**：维护时的 embedding（沉淀事实/技能，
        # 一次 7 个）占绝大多数；检索时的那一次被 `retrieve` span 包着，视觉上能看出
        # 是检索阶段。单独开一个 `embedding` kind 会让左栏筛选器变 8 个、一行放不下，
        # 收益不抵成本（讨论过 A/B/C 三方案，选 A）。
        async with span(
            "embedding",
            kind="maintenance",
            chars=len(content),
            # 前 120 字：能看出「嵌的是哪段记忆/知识」，不然只有一个字符数
            preview=content[:120],
        ) as sp:
            vector = _normalize((await self._embedder.embed([content]))[0])
            # 维度是**退出时才知道**的（要等 embedding 返回）
            sp.attrs["dims"] = len(vector)
            return vector

    def _embedding_value(self, embedding: Vector) -> Any:
        return json.dumps(embedding)

    async def add(
        self,
        content: str,
        *,
        type: str,
        scope: str = "default",
        expires_at: float | None = None,
        transaction: AsyncSession | None = None,
        **extra: Any,
    ) -> str:
        embedding = await self.prepare(content)
        if transaction is not None:
            return await self.add_prepared(
                content,
                embedding,
                transaction=transaction,
                type=type,
                scope=scope,
                expires_at=expires_at,
                **extra,
            )
        async with self._db.session() as s:
            vector_id = await self.add_prepared(
                content,
                embedding,
                transaction=s,
                type=type,
                scope=scope,
                expires_at=expires_at,
                **extra,
            )
            await s.commit()
        return vector_id

    def session(self) -> Any:
        """返回底层数据库会话上下文（供调用方包「向量+BM25」同一事务）。"""
        return self._db.session()

    async def add_prepared(
        self,
        content: str,
        embedding: Vector,
        *,
        transaction: AsyncSession,
        type: str,
        scope: str = "default",
        expires_at: float | None = None,
        **extra: Any,
    ) -> str:
        """只写入已准备的向量；情景来源重放返回原 ID（包括过期记录）。"""
        await _validate_transaction(self._db, transaction)
        source_columns = ("scope", "session_id", "entry_id", "kind", "chunk_index")
        has_source_key = all(name in self._table.c for name in source_columns)
        source_stmt = select(self._table.c["id"])
        if has_source_key:
            source_values = {"scope": scope, **extra}
            source_stmt = source_stmt.where(
                *(self._table.c[name] == source_values[name] for name in source_columns)
            )
            existing_id = (await transaction.execute(source_stmt)).scalar_one_or_none()
            if existing_id is not None:
                return existing_id
        vector_id = new_id()
        values: dict[str, Any] = {
            "id": vector_id,
            "content": content,
            "embedding": self._embedding_value(embedding),
            "type": type,
            "scope": scope,
            "expires_at": expires_at,
            "updated_at": time.time(),
            **extra,
        }
        dialect = transaction.get_bind().dialect.name
        if has_source_key and dialect in ("sqlite", "postgresql"):
            insert = sqlite_insert if dialect == "sqlite" else postgres_insert
            stmt = (
                insert(self._table)
                .values(**values)
                .on_conflict_do_nothing(index_elements=list(source_columns))
                .returning(self._table.c["id"])
            )
            inserted_id = (await transaction.execute(stmt)).scalar_one_or_none()
            if inserted_id is None:
                return (await transaction.execute(source_stmt)).scalar_one()
        else:
            await transaction.execute(self._table.insert().values(**values))
        return vector_id

    async def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        type: str | None = None,
        scopes: tuple[str, ...] | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> list[VectorHit]:
        vec = (await self._embedder.embed([query]))[0]
        return await self._search_by_vec(
            _normalize(vec),
            top_k,
            type,
            scopes,
            source,
            session_id,
            corpora,
            document_id,
            transaction,
        )

    async def search_by_embedding(
        self,
        embedding: Vector,
        top_k: int = 5,
        *,
        scopes: tuple[str, ...] | None = None,
        type: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> list[VectorHit]:
        """使用现有向量检索，事务内重评估不调用 embedding 模型。"""
        return await self._search_by_vec(
            _normalize(embedding), top_k, type, scopes, None, transaction=transaction
        )

    async def delete(self, vector_id: str, transaction: AsyncSession | None = None) -> None:
        stmt = delete(self._table).where(self._table.c["id"] == vector_id)
        if transaction is not None:
            await transaction.execute(stmt)
            return
        async with self._db.session() as s:
            await s.execute(stmt)
            await s.commit()

    async def list_rows(
        self,
        *,
        type: str | None = None,
        scopes: tuple[str, ...] | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
        transaction: AsyncSession | None = None,
    ) -> list[dict[str, Any]]:
        """浏览用分页（`ORDER BY updated_at DESC`），返回原始列。"""
        return await self._load_rows(
            type=type,
            scopes=scopes,
            source=source,
            session_id=session_id,
            corpora=corpora,
            document_id=document_id,
            transaction=transaction,
            order_by="updated_at DESC",
            limit=limit,
            offset=offset,
        )

    async def count_rows(
        self,
        *,
        type: str | None = None,
        scopes: tuple[str, ...] | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> int:
        """同上，只数总数（管理界面的 `total`）。"""
        rows = await self._load_rows(
            type=type,
            scopes=scopes,
            source=source,
            session_id=session_id,
            corpora=corpora,
            document_id=document_id,
            transaction=transaction,
        )
        return len(rows)

    async def recent(
        self,
        top_k: int = 5,
        *,
        type: str | None = None,
        scopes: tuple[str, ...] | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> list[VectorHit]:
        """时间召回：ORDER BY updated_at DESC（纯排名，score=0）。"""
        rows = await self._load_rows(
            type=type,
            scopes=scopes,
            source=source,
            session_id=session_id,
            corpora=corpora,
            document_id=document_id,
            transaction=transaction,
            order_by="updated_at DESC",
            limit=top_k,
        )
        return [
            VectorHit(
                id=r["id"],
                content=r["content"],
                score=0.0,
                metadata={k: v for k, v in r.items() if k not in ("id", "content", "embedding")},
            )
            for r in rows
        ]

    async def update(
        self, vector_id: str, *, transaction: AsyncSession | None = None, **fields: Any
    ) -> None:
        """更新字段（如 expires_at，用于 supersede 标记失效）。"""
        stmt = self._table.update().where(self._table.c["id"] == vector_id).values(**fields)
        if transaction is not None:
            await _validate_transaction(self._db, transaction)
            await transaction.execute(stmt)
            return
        async with self._db.session() as s:
            await s.execute(stmt)
            await s.commit()

    async def _search_by_vec(
        self,
        qv: Vector,
        top_k: int,
        type: str | None,
        scopes: tuple[str, ...] | None,
        source: str | None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> list[VectorHit]:
        rows = await self._load_rows(
            type=type,
            scopes=scopes,
            source=source,
            session_id=session_id,
            corpora=corpora,
            document_id=document_id,
            transaction=transaction,
        )
        scored: list[tuple[float, str, str, dict[str, Any]]] = []
        for r in rows:
            vec = tuple(json.loads(r["embedding"]))
            meta = {k: v for k, v in r.items() if k not in ("id", "content", "embedding")}
            scored.append((_dot(qv, vec), r["id"], r["content"], meta))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            VectorHit(id=mid, content=c, score=s, metadata=m) for s, mid, c, m in scored[:top_k]
        ]

    async def _load_rows(
        self,
        *,
        type: str | None,
        scopes: tuple[str, ...] | None,
        source: str | None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        transaction: AsyncSession | None = None,
        order_by: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[dict[str, Any]]:
        stmt = select(self._table)
        if type is not None:
            stmt = stmt.where(self._table.c["type"] == type)
        if scopes is not None:
            if not scopes:
                raise ValueError("scopes must not be empty")
            stmt = stmt.where(self._table.c["scope"].in_(scopes))
        if source is not None and "source" in self._table.c:
            stmt = stmt.where(self._table.c["source"] == source)
        if session_id is not None:
            if "session_id" not in self._table.c:
                raise ValueError("session_id filtering requires a session_id column")
            stmt = stmt.where(self._table.c["session_id"] == session_id)
        if corpora is not None:
            if not corpora:
                raise ValueError("corpora must not be empty")
            if "corpus" not in self._table.c:
                raise ValueError("corpus filtering requires a corpus column")
            stmt = stmt.where(self._table.c["corpus"].in_(corpora))
        if document_id is not None:
            if "document_id" not in self._table.c:
                raise ValueError("document_id filtering requires a document_id column")
            stmt = stmt.where(self._table.c["document_id"] == document_id)
        # 过期过滤：expires_at 为 null（永久）或未到期
        now = time.time()
        stmt = stmt.where(
            or_(
                self._table.c["expires_at"].is_(None),
                self._table.c["expires_at"] > now,
            )
        )
        if order_by is not None:
            stmt = stmt.order_by(text(order_by))
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset:
            stmt = stmt.offset(offset)
        if transaction is not None:
            await _validate_transaction(self._db, transaction)
            result = await transaction.execute(stmt)
            return [dict(r._mapping) for r in result]
        async with self._db.session() as s:
            result = await s.execute(stmt)
            return [dict(r._mapping) for r in result]


class NativeVectorStore(SqliteVectorStore):
    """Postgres(pgvector) / openGauss(DataVec) 原生 vector + HNSW 索引。

    embedding 列是原生 vector 类型（[[models]] 的 with_variant），检索走 SQL
    `<=>` 余弦距离（HNSW 索引加速），不需要 Python 暴力。
    """

    async def prepare(self, content: str) -> Vector:
        async with span(
            "embedding",
            kind="maintenance",
            chars=len(content),
            preview=content[:120],
        ) as sp:
            vector = tuple((await self._embedder.embed([content]))[0])
            sp.attrs["dims"] = len(vector)
            return vector

    def _embedding_value(self, embedding: Vector) -> Any:
        return list(embedding)

    async def _search_by_vec(
        self,
        qv: Vector,
        top_k: int,
        type: str | None,
        scopes: tuple[str, ...] | None,
        source: str | None,
        session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        document_id: str | None = None,
        transaction: AsyncSession | None = None,
    ) -> list[VectorHit]:
        # 余弦距离 `<=>`（越小越相似），HNSW 索引加速
        # with_variant 的基类型是 Text，因此显式使用原生距离运算符。
        distance = self._table.c["embedding"].op("<=>", return_type=Float)(list(qv))
        stmt = select(
            self._table.c["id"],
            self._table.c["content"],
            distance.label("distance"),
            *(c for c in self._table.c if c.name not in ("id", "content", "embedding")),
        )
        if type is not None:
            stmt = stmt.where(self._table.c["type"] == type)
        if scopes is not None:
            if not scopes:
                raise ValueError("scopes must not be empty")
            stmt = stmt.where(self._table.c["scope"].in_(scopes))
        if source is not None and "source" in self._table.c:
            stmt = stmt.where(self._table.c["source"] == source)
        if session_id is not None:
            if "session_id" not in self._table.c:
                raise ValueError("session_id filtering requires a session_id column")
            stmt = stmt.where(self._table.c["session_id"] == session_id)
        if corpora is not None:
            if not corpora:
                raise ValueError("corpora must not be empty")
            if "corpus" not in self._table.c:
                raise ValueError("corpus filtering requires a corpus column")
            stmt = stmt.where(self._table.c["corpus"].in_(corpora))
        if document_id is not None:
            if "document_id" not in self._table.c:
                raise ValueError("document_id filtering requires a document_id column")
            stmt = stmt.where(self._table.c["document_id"] == document_id)
        now = time.time()
        stmt = stmt.where(
            or_(
                self._table.c["expires_at"].is_(None),
                self._table.c["expires_at"] > now,
            )
        )
        stmt = stmt.order_by(distance).limit(top_k)
        if transaction is not None:
            await _validate_transaction(self._db, transaction)
            result = await transaction.execute(stmt)
            rows = result.all()
        else:
            async with self._db.session() as s:
                result = await s.execute(stmt)
                rows = result.all()
        # score = 1 - 余弦距离 = 余弦相似度（与 SqliteVectorStore 语义一致）
        hits: list[VectorHit] = []
        for r in rows:
            meta = {
                k: getattr(r, k)
                for k in self._table.c.keys()
                if k not in ("id", "content", "embedding")
            }
            hits.append(
                VectorHit(id=r.id, content=r.content, score=1.0 - r.distance, metadata=meta)
            )
        return hits


def create_vector_store(
    embedder: Embedder, db: Database, row_cls: type, backend: str | None = None
) -> VectorStore:
    """工厂：按 backend 创建向量存储实现。

    `backend=None` 时按 `db.backend` 推断——调用方通常只有 `Database`，
    让它自己回答，省掉「忘传 backend → PG 上按 SQLite 存 JSON」的坑。
    """
    backend = backend or getattr(db, "backend", "sqlite")
    if backend == "sqlite":
        return SqliteVectorStore(embedder, db, row_cls)
    if backend in ("postgres", "opengauss"):
        return NativeVectorStore(embedder, db, row_cls)
    raise ValueError(f"unsupported backend: {backend!r}")
