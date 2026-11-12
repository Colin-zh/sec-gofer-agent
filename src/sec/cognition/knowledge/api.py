"""知识库门面：静态资料的录入、发布与检索。

`public` 自动并入每次检索——制度对所有人可见是产品前提，不是选项。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from sec.cognition.block import PUBLIC_SCOPE
from sec.cognition.knowledge.ingestion import content_hashes
from sec.cognition.knowledge.models import Document, KnowledgeChunk
from sec.cognition.knowledge.publication import archive_document
from sec.cognition.store import VectorStoreBacked
from sec.retrieval.types import SearchFilters, SearchHit
from sec.storage.engine import Database
from sec.storage.keyword_store import create_keyword_index
from sec.storage.vector_store import VectorHit, VectorStore
from sec.utils.text import split_text


class Knowledge(VectorStoreBacked):
    """知识门面（静态知识，录入分路径 ingestion）。

    `public` 自动并入每次检索——制度对所有人可见是产品前提，不是选项；
    私有文档（用户上传的合同等）由调用方显式传入 `scopes`。

    Example:
        kb = Knowledge(create_vector_store(embedder, db, KnowledgeRow), db)
        await kb.ingest(Document(document_id="handbook", text="发布前需验收。"))
        hits = await kb.search("验收", scopes=("alice",))
    """

    kind = "knowledge"
    PUBLIC_SCOPE = PUBLIC_SCOPE

    @classmethod
    def with_public(cls, filters: SearchFilters) -> SearchFilters:
        """把 `public` 并入 scopes（已包含时原样返回）。

        **为什么公开**：BM25 是跨源共享分支（一张 `keyword_fts` 表一次查），
        不经过 `Knowledge.keyword_search` 这层包装。所以 [[cognition/api]] 的
        `Cognition.retrieve` 要在构造 filters 时就并入 `public`，否则
        scope=`public` 的知识库内容在 BM25 路永远查不到（只能靠向量路）。
        """
        if filters.scopes is None:
            return filters
        if cls.PUBLIC_SCOPE in filters.scopes:
            return filters
        return replace(filters, scopes=(cls.PUBLIC_SCOPE, *filters.scopes))

    async def vector_search(
        self, query: str, top_k: int, filters: SearchFilters
    ) -> list[SearchHit]:
        return await super().vector_search(query, top_k, self.with_public(filters))

    async def keyword_search(
        self, query: str, top_k: int, filters: SearchFilters
    ) -> list[SearchHit]:
        return await super().keyword_search(query, top_k, self.with_public(filters))

    async def time_search(self, top_k: int, filters: SearchFilters) -> list[SearchHit]:
        return await super().time_search(top_k, self.with_public(filters))

    def __init__(
        self,
        vector_store: VectorStore,
        db: Database,
        *,
        backend: str | None = None,
        keyword_index: Any | None = None,
    ) -> None:
        """知识库：向量 + BM25 双索引。

        `keyword_index` 不传时**自建**（`Knowledge` 自己有 `db`，不需要外部注入）——
        这是修掉「知识库只能向量检索」的关键：以前 `super().__init__()` 没传
        keyword_index，`keyword_fts` 里从来没有 `source_kind='knowledge'` 的行。

        两套实例共享同一张 `keyword_fts` 表，所以和 `Memory` 的索引互不干扰。
        """
        resolved = backend or getattr(db, "backend", "sqlite")
        super().__init__(
            vector_store,
            keyword_index if keyword_index is not None else create_keyword_index(db, resolved),
        )
        self._db = db

    def attach_keyword_index(self, keyword_index: Any) -> None:
        """换成外部 BM25 索引实例（`Cognition` 让三源共用同一个）。"""
        self._keyword_index = keyword_index

    @property
    def keyword_index(self) -> Any:
        """BM25 索引（`Cognition` 建跨源 Retriever 时复用）。"""
        return self._keyword_index

    async def ingest(self, document: Document, *, chunk_size: int = 800) -> int:
        """录入：切分 chunk → 嵌入 → 索引（content_hash 幂等 + 向量/BM25 同一事务）。"""
        count = 0
        if self._keyword_index is not None:
            await self._keyword_index.ensure_table()
        chunks = split_text(document.text, chunk_size)
        for i, (text, content_hash) in enumerate(zip(chunks, content_hashes(chunks), strict=True)):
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
        from sec.cognition.knowledge.ingestion import content_hash_exists

        return await content_hash_exists(self._db, content_hash)

    async def corpora(self, *, scopes: tuple[str, ...]) -> list[dict[str, object]]:
        """列出语料库（管理界面用）：每个 corpus 的文档数 / 块数 / 最后更新时间。

        `scopes` 必填非空 —— 和 `search()` 一样，不给「查所有租户」的默认值。
        `public` 由调用方显式并进来（`with_public()`）。
        """
        if not scopes:
            raise ValueError("knowledge scopes must not be empty")
        rows = await self.list_rows(scopes=scopes, limit=100_000)
        buckets: dict[str, dict[str, object]] = {}
        for row in rows:
            corpus = str(row.get("corpus") or "default")
            bucket = buckets.setdefault(
                corpus, {"corpus": corpus, "documents": set(), "chunks": 0, "updated_at": 0.0}
            )
            documents = bucket["documents"]
            assert isinstance(documents, set)
            documents.add(str(row.get("document_id") or ""))
            bucket["chunks"] = int(str(bucket["chunks"])) + 1
            bucket["updated_at"] = max(
                float(str(bucket["updated_at"])), float(str(row.get("updated_at") or 0.0))
            )
        return [
            {
                "corpus": item["corpus"],
                "documents": len(item["documents"]),  # type: ignore[arg-type]
                "chunks": item["chunks"],
                "updated_at": item["updated_at"],
            }
            for item in sorted(
                buckets.values(), key=lambda x: float(str(x["updated_at"])), reverse=True
            )
        ]

    async def delete_document(self, document_id: str, *, scopes: tuple[str, ...]) -> int:
        """删掉一个文档的**所有块**（含 keyword index，防幽灵检索）。

        只删 title/正文块，不动别的文档。返回删掉的块数。
        """
        if not scopes:
            raise ValueError("knowledge scopes must not be empty")
        rows = await self.list_rows(scopes=scopes, document_id=document_id, limit=100_000)
        if self._keyword_index is not None:
            await self._keyword_index.ensure_table()
        deleted = 0
        async with self._store.session() as tx:
            for row in rows:
                chunk_id = str(row.get("id") or "")
                if not chunk_id:
                    continue
                await self._store.delete(chunk_id, transaction=tx)
                if self._keyword_index is not None:
                    await self._keyword_index.delete(chunk_id, transaction=tx)
                deleted += 1
            await tx.commit()
        return deleted

    async def version(self, document_id: str, new_version: str, *, scopes: tuple[str, ...]) -> None:
        """归档旧版本（`document_id` + `scopes` 精确匹配）。

        `new_version` 不含内容——新版本要重新 `ingest(Document(version=...))`。
        """
        await archive_document(self._store, document_id, scopes=scopes)
        del new_version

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
