"""知识库（静态）：预灌入的文档/手册，检索复用 VectorStore。"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass

from sqlalchemy import select

from sec.cognition.evidence import EvidenceRef
from sec.cognition.store import VectorStoreBacked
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

    Example:
        kb = Knowledge(create_vector_store(embedder, db, KnowledgeRow), db)
        doc = Document(document_id="handbook", text="发布前需验收。", version="v1")
        n = await kb.ingest(doc, chunk_size=20)         # 切分 + content_hash 幂等
        await kb.version("handbook", "v2")               # 旧版本归档
    """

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

    async def version(self, document_id: str, new_version: str) -> None:
        """版本更新：旧版本归档（标记过期）。"""
        hits = await self._store.search(document_id, top_k=100)
        for h in hits:
            if h.metadata.get("document_id") == document_id:
                await self._store.update(h.id, expires_at=time.time())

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
