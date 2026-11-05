"""知识库（静态）：预灌入的文档/手册，检索复用 VectorStore。"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, replace

from sqlalchemy import select

from sec.cognition.evidence import EvidenceRef
from sec.cognition.store import VectorStoreBacked
from sec.retrieval.types import SearchFilters, SearchHit
from sec.storage.engine import Database
from sec.storage.models import KnowledgeRow
from sec.storage.vector_store import VectorHit, VectorStore
from sec.utils.text import split_text


@dataclass(frozen=True, slots=True)
class Document:
    """ingest 的输入文档。"""

    document_id: str
    text: str
    version: str = "v1"
    corpus: str = "default"
    scope: str = "default"
    authority: str = "project_policy"


@dataclass(frozen=True, slots=True)
class KnowledgeChunk:
    """知识块（检索单位）。"""

    text: str
    document_id: str
    document_version: str = "v1"
    corpus: str = "default"
    scope: str = "default"
    locator: str = ""
    authority: str = "project_policy"
    content_hash: str = ""
    valid_until: float | None = None


@dataclass(frozen=True, slots=True)
class KnowledgeHit:
    """检索命中的知识块。"""

    id: str
    chunk: KnowledgeChunk
    score: float

    def to_ref(self) -> EvidenceRef:
        """转统一证据引用（source_kind=knowledge）。"""
        return EvidenceRef(
            source_kind="knowledge",
            source_id=self.id,
            content=self.chunk.text,
            score=self.score,
            source_version=self.chunk.document_version,
            locator=self.chunk.locator,
        )


class Knowledge(VectorStoreBacked):
    """知识门面（静态知识，录入分路径 ingestion）。

    `public` 自动并入每次检索——制度对所有人可见是产品前提，不是选项；
    私有文档（用户上传的合同等）由调用方显式传入 `scopes`。

    Example:
        kb = Knowledge(create_vector_store(embedder, db, KnowledgeRow), db)
        doc = Document(document_id="handbook", text="发布前需验收。", version="v1")
        n = await kb.ingest(doc, chunk_size=20)         # 切分 + content_hash 幂等
        await kb.version("handbook", "v2", scopes=("public",))   # 旧版本归档
    """

    PUBLIC_SCOPE = "public"

    @classmethod
    def _with_public(cls, filters: SearchFilters) -> SearchFilters:
        """把 `public` 并入 scopes（已包含时原样返回）。"""
        if filters.scopes is None:
            return filters
        if cls.PUBLIC_SCOPE in filters.scopes:
            return filters
        return replace(filters, scopes=(cls.PUBLIC_SCOPE, *filters.scopes))

    async def vector_search(
        self, query: str, top_k: int, filters: SearchFilters
    ) -> list[SearchHit]:
        return await super().vector_search(query, top_k, self._with_public(filters))

    async def keyword_search(
        self, query: str, top_k: int, filters: SearchFilters
    ) -> list[SearchHit]:
        return await super().keyword_search(query, top_k, self._with_public(filters))

    async def time_search(self, top_k: int, filters: SearchFilters) -> list[SearchHit]:
        return await super().time_search(top_k, self._with_public(filters))

    kind = "knowledge"

    def __init__(self, vector_store: VectorStore, db: Database) -> None:
        super().__init__(vector_store)
        self._db = db

    async def ingest(self, document: Document, *, chunk_size: int = 800) -> int:
        """录入：切分 chunk → 嵌入 → 索引（content_hash 幂等 + 向量/BM25 同一事务）。"""
        count = 0
        if self._keyword_index is not None:
            await self._keyword_index.ensure_table()
        for i, text in enumerate(split_text(document.text, chunk_size)):
            content_hash = hashlib.sha256(text.encode()).hexdigest()
            if await self._content_hash_exists(content_hash):
                continue
            async with self._store.session() as tx:
                doc_id = await self._store.add(
                    text,
                    type="knowledge",
                    scope=document.scope,
                    expires_at=None,
                    document_id=document.document_id,
                    document_version=document.version,
                    corpus=document.corpus,
                    locator=f"chunk-{i}",
                    authority=document.authority,
                    content_hash=content_hash,
                    transaction=tx,
                )
                if self._keyword_index is not None:
                    await self._keyword_index.add(
                        doc_id,
                        text,
                        self.kind,
                        scope=document.scope,
                        corpus=document.corpus,
                        document_id=document.document_id,
                        transaction=tx,
                    )
                await tx.commit()
            count += 1
        return count

    async def _content_hash_exists(self, content_hash: str) -> bool:
        """查询 content_hash 列，判断是否已导入（持久化幂等，不依赖内存）。"""
        async with self._db.session() as s:
            stmt = select(KnowledgeRow.id).where(KnowledgeRow.content_hash == content_hash)
            return (await s.execute(stmt)).scalar_one_or_none() is not None

    async def version(
        self,
        document_id: str,
        new_version: str,
        *,
        scopes: tuple[str, ...],
    ) -> None:
        """归档旧版本：把该文档的现存 chunk 标记过期（`document_id` + `scopes` 精确匹配）。

        `new_version` 不含内容——新版本要重新 `ingest(Document(version=...))`；
        这里只负责让旧版本退出检索（`valid_until` 过滤）。

        `scopes` 必填：归档是**破坏性管理操作**，多租户下漏传会连带归档他人的同名文档。
        """
        if not scopes:
            raise ValueError("knowledge scopes must not be empty")
        if not document_id.strip():
            raise ValueError("document_id must be nonempty")
        # 精确过滤（SQL WHERE）：不用向量检索代替 `document_id = ?`
        hits = await self._store.search(
            document_id,
            top_k=10_000,
            document_id=document_id,
            scopes=scopes,
        )
        now = time.time()
        for hit in hits:
            await self._store.update(hit.id, expires_at=now)
        del new_version  # 仅为调用方语义清晰保留；版本字段由 ingest 写入

    @staticmethod
    def _to_chunk(hit: VectorHit) -> KnowledgeChunk:
        meta = hit.metadata
        return KnowledgeChunk(
            text=hit.content,
            document_id=meta.get("document_id", ""),
            document_version=meta.get("document_version", "v1"),
            corpus=meta.get("corpus", "default"),
            scope=meta.get("scope", "default"),
            locator=meta.get("locator", ""),
            authority=meta.get("authority", "project_policy"),
            content_hash=meta.get("content_hash", ""),
            valid_until=meta.get("expires_at"),
        )
