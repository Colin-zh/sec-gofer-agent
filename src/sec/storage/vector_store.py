"""向量存储。

VectorStore 协议 + SQLite 实现（暴力余弦，Python 内建点积）+ 工厂。
后置：pgvector（HNSW 索引，数据量大时切换，接口不变）。
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy import delete, or_, select

from sec.llm.embedding import Embedder
from sec.storage.engine import Database

type Vector = tuple[float, ...]


@dataclass(frozen=True, slots=True)
class VectorHit:
    """检索命中结果。"""

    id: str
    content: str
    score: float  # 余弦相似度（归一化后点积即余弦）
    metadata: dict[str, Any] = field(default_factory=dict)  # 差异字段（origin/subject/...）


class VectorStore(Protocol):
    """底层向量检索协议（记忆/知识库共用，多实现可插拔）。"""

    async def add(
        self,
        content: str,
        *,
        type: str,
        scope: str = "default",
        expires_at: float | None = None,
        **extra: Any,
    ) -> str: ...

    async def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        type: str | None = None,
        scope: str | None = None,
        origin: str | None = None,
    ) -> list[VectorHit]: ...

    async def search_by_embedding(self, embedding: Vector, top_k: int = 5) -> list[VectorHit]: ...

    async def delete(self, vector_id: str) -> None: ...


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

    async def add(
        self,
        content: str,
        *,
        type: str,
        scope: str = "default",
        expires_at: float | None = None,
        **extra: Any,
    ) -> str:
        vec = await self._embedder.embed([content])
        embedding = _normalize(vec[0])
        vector_id = uuid.uuid4().hex
        values: dict[str, Any] = {
            "id": vector_id,
            "content": content,
            "embedding": json.dumps(embedding),
            "type": type,
            "scope": scope,
            "expires_at": expires_at,
            "updated_at": time.time(),
            **extra,
        }
        async with self._db.session() as s:
            await s.execute(self._table.insert().values(**values))
            await s.commit()
        return vector_id

    async def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        type: str | None = None,
        scope: str | None = None,
        origin: str | None = None,
    ) -> list[VectorHit]:
        vec = (await self._embedder.embed([query]))[0]
        return await self._search_by_vec(_normalize(vec), top_k, type, scope, origin)

    async def search_by_embedding(self, embedding: Vector, top_k: int = 5) -> list[VectorHit]:
        return await self._search_by_vec(_normalize(embedding), top_k, None, None, None)

    async def delete(self, vector_id: str) -> None:
        async with self._db.session() as s:
            await s.execute(delete(self._table).where(self._table.c["id"] == vector_id))
            await s.commit()

    async def _search_by_vec(
        self,
        qv: Vector,
        top_k: int,
        type: str | None,
        scope: str | None,
        origin: str | None,
    ) -> list[VectorHit]:
        rows = await self._load_rows(type=type, scope=scope, origin=origin)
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
        scope: str | None,
        origin: str | None,
    ) -> list[dict[str, Any]]:
        stmt = select(self._table)
        if type is not None:
            stmt = stmt.where(self._table.c["type"] == type)
        if scope is not None:
            stmt = stmt.where(self._table.c["scope"] == scope)
        if origin is not None and "origin" in self._table.c:
            stmt = stmt.where(self._table.c["origin"] == origin)
        # 过期过滤：expires_at 为 null（永久）或未到期
        now = time.time()
        stmt = stmt.where(
            or_(
                self._table.c["expires_at"].is_(None),
                self._table.c["expires_at"] > now,
            )
        )
        async with self._db.session() as s:
            result = await s.execute(stmt)
            return [dict(r._mapping) for r in result]


class NativeVectorStore:
    """Postgres(pgvector) / openGauss(DataVec) 原生 vector + HNSW 索引。

    embedding 列是原生 vector 类型（[[models]] 的 with_variant），检索走 SQL
    `<=>` 余弦距离（HNSW 索引加速），不需要 Python 暴力。
    """

    def __init__(self, embedder: Embedder, db: Database, row_cls: type) -> None:
        self._embedder = embedder
        self._db = db
        self._table = row_cls.__table__

    async def add(
        self,
        content: str,
        *,
        type: str,
        scope: str = "default",
        expires_at: float | None = None,
        **extra: Any,
    ) -> str:
        vec = (await self._embedder.embed([content]))[0]
        vector_id = uuid.uuid4().hex
        values: dict[str, Any] = {
            "id": vector_id,
            "content": content,
            "embedding": list(vec),  # pgvector 的 bind_processor 转成 [x,y,...]
            "type": type,
            "scope": scope,
            "expires_at": expires_at,
            "updated_at": time.time(),
            **extra,
        }
        async with self._db.session() as s:
            await s.execute(self._table.insert().values(**values))
            await s.commit()
        return vector_id

    async def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        type: str | None = None,
        scope: str | None = None,
        origin: str | None = None,
    ) -> list[VectorHit]:
        vec = (await self._embedder.embed([query]))[0]
        return await self._search_by_vec(list(vec), top_k, type, scope, origin)

    async def search_by_embedding(self, embedding: Vector, top_k: int = 5) -> list[VectorHit]:
        return await self._search_by_vec(list(embedding), top_k, None, None, None)

    async def delete(self, vector_id: str) -> None:
        async with self._db.session() as s:
            await s.execute(delete(self._table).where(self._table.c["id"] == vector_id))
            await s.commit()

    async def _search_by_vec(
        self,
        qv: list[float],
        top_k: int,
        type: str | None,
        scope: str | None,
        origin: str | None,
    ) -> list[VectorHit]:
        # 余弦距离 `<=>`（越小越相似），HNSW 索引加速
        distance = self._table.c["embedding"].cosine_distance(qv)
        stmt = select(
            self._table.c["id"],
            self._table.c["content"],
            distance.label("distance"),
        )
        if type is not None:
            stmt = stmt.where(self._table.c["type"] == type)
        if scope is not None:
            stmt = stmt.where(self._table.c["scope"] == scope)
        if origin is not None and "origin" in self._table.c:
            stmt = stmt.where(self._table.c["origin"] == origin)
        now = time.time()
        stmt = stmt.where(
            or_(
                self._table.c["expires_at"].is_(None),
                self._table.c["expires_at"] > now,
            )
        )
        stmt = stmt.order_by(distance).limit(top_k)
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
    embedder: Embedder, db: Database, row_cls: type, backend: str = "sqlite"
) -> VectorStore:
    """工厂：按 backend 创建向量存储实现。"""
    if backend == "sqlite":
        return SqliteVectorStore(embedder, db, row_cls)
    if backend in ("postgres", "opengauss"):
        return NativeVectorStore(embedder, db, row_cls)
    raise ValueError(f"unsupported backend: {backend!r}")
