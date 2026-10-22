"""Database-backed knowledge metadata/chunks with originals in object storage."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from time import time
from typing import Protocol
from urllib.parse import quote

from sqlalchemy import (
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    and_,
    delete,
    insert,
    inspect,
    or_,
    select,
    text,
    update,
)

from sec._types.embedding import Embedder
from sec.knowledge.index import (
    IndexingResult,
    KnowledgeChunkPreview,
    KnowledgeDocument,
)
from sec.knowledge.ingest import (
    DocumentChunk,
    KnowledgeIngestionError,
    chunk_sections,
    extract_document,
)
from sec.knowledge.object_store import KnowledgeObjectStore
from sec.knowledge.types import KnowledgeCitation, KnowledgeHit
from sec.storage.memory_store._search import keyword_terms
from sec.storage.memory_store._search import rrf_fuse
from sec.storage.memory_store._vector import (
    decode_embedding,
    encode_embedding,
    ensure_vector_column,
    is_vector_dialect,
)


class AsyncDatabase(Protocol):
    async def run_sync(self, operation): ...

    def session(self): ...

    def transaction(self): ...


class KnowledgeBlobStore(Protocol):
    def key_for(
        self,
        *,
        workspace: str,
        source_id: str,
        document_id: str,
        filename: str,
    ) -> str: ...

    def upload(self, key: str, content: bytes, filename: str) -> None: ...

    def delete(self, key: str) -> None: ...

    def healthcheck(self) -> None: ...


class DatabaseKnowledgeIndex:
    """Persist indexed text in the configured SQL database, never on disk."""

    def __init__(
        self,
        database: AsyncDatabase,
        workspace: Path,
        *,
        object_store: KnowledgeBlobStore | None,
        embedder: Embedder | None = None,
        vector_dim: int = 1536,
    ) -> None:
        self._database = database
        self._workspace = str(Path(workspace).expanduser().resolve())
        self._workspace_id = hashlib.sha256(
            self._workspace.encode("utf-8")
        ).hexdigest()
        self._object_store = object_store
        self._embedder = embedder
        self._vector_dim = vector_dim
        self._vector_enabled = False
        self._dialect = ""
        self._metadata = MetaData()
        self._documents = Table(
            "sec_knowledge_documents",
            self._metadata,
            # Document IDs are workspace-derived; including workspace_id in every
            # key and query prevents cross-workspace result leakage.
            Column("id", String(64), primary_key=True),
            Column("workspace_id", String(64), nullable=False),
            Column("source_id", String(64), nullable=False),
            Column("filename", String(512), nullable=False),
            Column("content_hash", String(64), nullable=False),
            Column("status", String(32), nullable=False),
            Column("chunk_count", Integer, nullable=False),
            Column("updated_at", Float, nullable=False),
            Column("error", Text),
            Column("object_key", Text, nullable=False),
            Column("enabled", Boolean, nullable=False, server_default=text("1")),
            UniqueConstraint(
                "workspace_id", "source_id", "filename",
                name="uq_sec_knowledge_document_name",
            ),
            schema=None,
            extend_existing=True,
        )
        self._chunks = Table(
            "sec_knowledge_chunks",
            self._metadata,
            Column("id", String(64), primary_key=True),
            Column(
                "document_id",
                String(64),
                ForeignKey("sec_knowledge_documents.id", ondelete="CASCADE"),
                nullable=False,
            ),
            Column("workspace_id", String(64), nullable=False),
            Column("source_id", String(64), nullable=False),
            Column("chunk_index", Integer, nullable=False),
            Column("text", Text, nullable=False),
            Column("location", Text),
            schema=None,
            extend_existing=True,
        )
        self._config = Table(
            "sec_knowledge_workspace_config",
            self._metadata,
            Column("workspace_id", String(64), primary_key=True),
            Column("config_json", Text, nullable=False),
            Column("updated_at", Float, nullable=False),
            schema=None,
            extend_existing=True,
        )
        Index(
            "idx_sec_knowledge_chunks_workspace_source",
            self._chunks.c.workspace_id,
            self._chunks.c.source_id,
        )
        self._lock = asyncio.Lock()
        self._closed = False

    @property
    def workspace_id(self) -> str:
        return self._workspace_id

    def set_object_store(self, object_store: KnowledgeBlobStore) -> None:
        self._object_store = object_store

    async def initialize(self) -> None:
        if self._closed:
            raise RuntimeError("database knowledge index is closed")
        self._dialect = await self._database.run_sync(self._initialize_schema)
        self._vector_enabled = (
            self._embedder is not None and is_vector_dialect(self._dialect)
        )

    @property
    def retrieval_mode(self) -> str:
        return "hybrid_vector" if self._vector_enabled else "keyword"

    def _initialize_schema(self, connection) -> str:
        self._metadata.create_all(connection)
        self._ensure_enabled_column(connection)
        dialect = connection.dialect.name
        if self._embedder is not None and is_vector_dialect(dialect):
            ensure_vector_column(
                connection,
                self._chunks.name,
                "embedding_vec",
                self._vector_dim,
                index_name="idx_sec_knowledge_chunks_embedding",
            )
        return dialect

    @staticmethod
    def _ensure_enabled_column(connection) -> None:
        """幂等补齐旧库缺失的 enabled 列。"""
        columns = {
            column["name"]
            for column in inspect(connection).get_columns(
                "sec_knowledge_documents"
            )
        }
        if "enabled" not in columns:
            connection.execute(
                text(
                    "ALTER TABLE sec_knowledge_documents "
                    "ADD COLUMN enabled BOOLEAN NOT NULL DEFAULT TRUE"
                )
            )

    async def load_config(self):
        self._ensure_open()
        from sec.knowledge.workspace import WorkspaceKnowledgeConfig

        async with self._database.session() as session:
            result = await session.execute(
                select(self._config.c.config_json).where(
                    self._config.c.workspace_id == self._workspace_id
                )
            )
            config_json = result.scalar_one_or_none()
        if config_json is None:
            return WorkspaceKnowledgeConfig()
        try:
            data = json.loads(config_json)
        except json.JSONDecodeError as exc:
            raise ValueError("invalid workspace knowledge configuration in database") from exc
        if not isinstance(data, dict):
            raise ValueError("workspace knowledge configuration must be a JSON object")
        return WorkspaceKnowledgeConfig.from_mapping(data)

    async def has_config(self) -> bool:
        self._ensure_open()
        async with self._database.session() as session:
            result = await session.execute(
                select(self._config.c.workspace_id).where(
                    self._config.c.workspace_id == self._workspace_id
                )
            )
            return result.scalar_one_or_none() is not None

    async def save_config(self, config) -> None:
        self._ensure_open()
        payload = json.dumps(config.to_mapping(), ensure_ascii=False, separators=(",", ":"))
        async with self._database.transaction() as session:
            exists = await session.execute(
                select(self._config.c.workspace_id).where(
                    self._config.c.workspace_id == self._workspace_id
                )
            )
            if exists.scalar_one_or_none() is None:
                await session.execute(insert(self._config).values(
                    workspace_id=self._workspace_id,
                    config_json=payload,
                    updated_at=time(),
                ))
            else:
                await session.execute(
                    update(self._config)
                    .where(self._config.c.workspace_id == self._workspace_id)
                    .values(config_json=payload, updated_at=time())
                )

    async def ingest(
        self,
        *,
        source_id: str,
        filename: str,
        content: bytes,
    ) -> IndexingResult:
        if self._closed:
            raise RuntimeError("database knowledge index is closed")
        safe_name = Path(filename).name
        if not safe_name or safe_name != filename:
            raise ValueError("knowledge filename must be a single file name")
        if len(safe_name) > 512:
            raise ValueError("knowledge filename must not exceed 512 characters")
        if self._object_store is None:
            raise RuntimeError(
                "database file knowledge requires S3-compatible object storage"
            )
        async with self._lock:
            return await self._ingest_locked(source_id, safe_name, content)

    async def _ingest_locked(
        self,
        source_id: str,
        filename: str,
        content: bytes,
    ) -> IndexingResult:
        content_hash = hashlib.sha256(content).hexdigest()
        document_id = hashlib.sha256(
            f"{self._workspace_id}\x00{source_id}\x00{filename.casefold()}".encode()
        ).hexdigest()
        async with self._database.session() as session:
            existing_result = await session.execute(
                select(self._documents).where(
                    and_(
                        self._documents.c.workspace_id == self._workspace_id,
                        self._documents.c.source_id == source_id,
                        self._documents.c.filename == filename,
                    )
                )
            )
            existing = existing_result.mappings().one_or_none()
            vectors_complete = True
            if existing is not None and self._vector_enabled:
                vector_count = await session.scalar(
                    text(
                        "SELECT COUNT(*) FROM sec_knowledge_chunks "
                        "WHERE document_id=:document_id "
                        "AND workspace_id=:workspace_id "
                        "AND embedding_vec IS NOT NULL"
                    ),
                    {
                        "document_id": existing["id"],
                        "workspace_id": self._workspace_id,
                    },
                )
                vectors_complete = vector_count == existing["chunk_count"]
        if (
            existing is not None
            and existing["content_hash"] == content_hash
            and existing["status"] == "indexed"
            and vectors_complete
        ):
            return IndexingResult(
                existing["id"], "indexed", existing["chunk_count"], unchanged=True
            )

        sections = await asyncio.to_thread(extract_document, filename, content)
        chunks = chunk_sections(
            sections,
            max_tokens=getattr(self._embedder, "max_input_tokens", None),
        )
        embeddings = await self._embed_chunks(chunks)
        object_key = self._object_store.key_for(
            workspace=self._workspace,
            source_id=source_id,
            document_id=f"{document_id}-{content_hash[:16]}",
            filename=filename,
        )
        upload_object = existing is None or existing["object_key"] != object_key
        if upload_object:
            await asyncio.to_thread(
                self._object_store.upload,
                object_key,
                content,
                filename,
            )
        try:
            async with self._database.transaction() as session:
                current_result = await session.execute(
                    select(self._documents.c.id).where(
                        and_(
                            self._documents.c.workspace_id == self._workspace_id,
                            self._documents.c.source_id == source_id,
                            self._documents.c.filename == filename,
                        )
                    )
                )
                current_id = current_result.scalar_one_or_none()
                values = {
                    "id": document_id,
                    "workspace_id": self._workspace_id,
                    "source_id": source_id,
                    "filename": filename,
                    "content_hash": content_hash,
                    "status": "indexed",
                    "chunk_count": len(chunks),
                    "updated_at": time(),
                    "error": None,
                    "object_key": object_key,
                }
                if current_id is None:
                    await session.execute(
                        insert(self._documents).values(**values, enabled=True)
                    )
                else:
                    await session.execute(
                        update(self._documents)
                        .where(self._documents.c.id == current_id)
                        .values(**values)
                    )
                    await session.execute(
                        delete(self._chunks).where(
                            and_(
                                self._chunks.c.document_id == current_id,
                                self._chunks.c.workspace_id == self._workspace_id,
                            )
                        )
                    )
                chunk_values = [
                    {
                        "id": hashlib.sha256(
                            f"{document_id}\x00{content_hash}\x00{chunk.index}".encode()
                        ).hexdigest(),
                        "document_id": document_id,
                        "workspace_id": self._workspace_id,
                        "source_id": source_id,
                        "chunk_index": chunk.index,
                        "text": chunk.text,
                        "location": chunk.location,
                    }
                    for chunk in chunks
                ]
                await session.execute(insert(self._chunks), chunk_values)
                if embeddings:
                    await session.execute(
                        text(
                            "UPDATE sec_knowledge_chunks SET embedding_vec = "
                            "CAST(CAST(:vector AS text) AS vector) WHERE id = :id"
                        ),
                        [
                            {
                                "id": values["id"],
                                "vector": encode_embedding(embedding),
                            }
                            for values, embedding in zip(
                                chunk_values, embeddings, strict=True
                            )
                        ],
                    )
        except Exception as database_error:
            if upload_object:
                try:
                    await asyncio.to_thread(self._object_store.delete, object_key)
                except Exception as cleanup_error:
                    raise RuntimeError(
                        f"knowledge database update failed ({type(database_error).__name__}); "
                        f"uploaded object cleanup also failed ({type(cleanup_error).__name__})"
                    ) from database_error
            raise
        if existing is not None and existing["object_key"] != object_key:
            try:
                await asyncio.to_thread(
                    self._object_store.delete, existing["object_key"]
                )
            except Exception as exc:
                raise RuntimeError(
                    "document was indexed but the previous object could not be removed"
                ) from exc
        return IndexingResult(document_id, "indexed", len(chunks))

    async def _embed_chunks(
        self,
        chunks: Sequence[DocumentChunk],
    ) -> tuple[tuple[float, ...], ...]:
        if not self._vector_enabled:
            return ()
        if self._embedder is None:
            raise RuntimeError("vector indexing requires an embedding provider")
        vectors: list[tuple[float, ...]] = []
        for offset in range(0, len(chunks), 64):
            batch = await self._embedder.embed([
                chunk.text for chunk in chunks[offset:offset + 64]
            ])
            if len(batch) != min(64, len(chunks) - offset):
                raise ValueError("embedding provider returned an unexpected vector count")
            for vector in batch:
                decoded = decode_embedding(vector)
                if decoded is None or len(decoded) != self._vector_dim:
                    raise ValueError(
                        f"embedding dimension must be {self._vector_dim}"
                    )
                vectors.append(decoded)
        return tuple(vectors)

    async def search(
        self,
        query: str,
        *,
        limit: int = 5,
        source_ids: tuple[str, ...] | None = None,
    ) -> tuple[KnowledgeHit, ...]:
        self._ensure_open()
        if self._vector_enabled:
            return await self._hybrid_vector_search(
                query,
                limit=limit,
                source_ids=source_ids,
            )
        terms = keyword_terms(query)
        if not terms:
            return ()
        predicates = [
            self._chunks.c.workspace_id == self._workspace_id,
            self._documents.c.workspace_id == self._workspace_id,
            self._documents.c.status == "indexed",
            self._documents.c.enabled.is_(True),
            or_(*(self._chunks.c.text.ilike(f"%{term}%") for term in terms)),
        ]
        if source_ids is not None:
            if not source_ids:
                return ()
            predicates.append(self._chunks.c.source_id.in_(source_ids))
        async with self._database.session() as session:
            result = await session.execute(
                select(
                    self._chunks.c.source_id,
                    self._chunks.c.text,
                    self._chunks.c.location,
                    self._documents.c.id,
                    self._documents.c.filename,
                )
                .join(
                    self._documents,
                    self._documents.c.id == self._chunks.c.document_id,
                )
                .where(and_(*predicates))
                .limit(limit * 5)
            )
            rows = result.mappings().all()
        hits = []
        for row in rows:
            score = sum(term.casefold() in row["text"].casefold() for term in terms)
            hits.append(KnowledgeHit(
                text=row["text"],
                citation=KnowledgeCitation(
                    source_id=row["source_id"],
                    source_name=row["source_id"],
                    uri=f"knowledge://{quote(row['source_id'])}/{row['id']}",
                    title=row["filename"],
                    location=row["location"],
                ),
                score=float(score),
            ))
        return tuple(sorted(
            hits,
            key=lambda hit: (hit.score, hit.citation.source_id, hit.citation.uri),
            reverse=True,
        )[:limit])

    async def _hybrid_vector_search(
        self,
        query: str,
        *,
        limit: int,
        source_ids: tuple[str, ...] | None,
    ) -> tuple[KnowledgeHit, ...]:
        if self._embedder is None:
            raise RuntimeError("vector retrieval requires an embedding provider")
        (query_vector,) = await self._embedder.embed([query])
        decoded = decode_embedding(query_vector)
        if decoded is None or len(decoded) != self._vector_dim:
            raise ValueError(f"embedding dimension must be {self._vector_dim}")
        vector_text = encode_embedding(decoded)

        source_filter, source_params = _source_filter("c.source_id", source_ids)
        params: dict[str, object] = {
            "workspace_id": self._workspace_id,
            "query_vector": vector_text,
            "limit": limit * 3,
            **source_params,
        }
        vector_rows = []
        async with self._database.session() as session:
            vector_result = await session.execute(
                text(
                    "SELECT c.id, (c.embedding_vec <=> "
                    "CAST(CAST(:query_vector AS text) AS vector)) AS distance "
                    "FROM sec_knowledge_chunks AS c "
                    "JOIN sec_knowledge_documents AS d ON d.id=c.document_id "
                    "WHERE c.workspace_id=:workspace_id "
                    "AND d.workspace_id=:workspace_id AND d.status='indexed' "
                    "AND d.enabled = 1 "
                    "AND c.embedding_vec IS NOT NULL "
                    f"{source_filter} "
                    "ORDER BY distance LIMIT :limit"
                ),
                params,
            )
            vector_rows = vector_result.mappings().all()

            terms = keyword_terms(query)
            keyword_ids: list[str] = []
            if terms:
                keyword_predicate = or_(*(
                    self._chunks.c.text.ilike(f"%{term}%") for term in terms
                ))
                keyword_statement = (
                    select(self._chunks.c.id, self._chunks.c.text)
                    .join(
                        self._documents,
                        self._documents.c.id == self._chunks.c.document_id,
                    )
                    .where(
                        and_(
                            self._chunks.c.workspace_id == self._workspace_id,
                            self._documents.c.workspace_id == self._workspace_id,
                            self._documents.c.status == "indexed",
                            self._documents.c.enabled.is_(True),
                            keyword_predicate,
                        )
                    )
                    .limit(limit * 3)
                )
                if source_ids is not None:
                    if not source_ids:
                        return ()
                    keyword_statement = keyword_statement.where(
                        self._chunks.c.source_id.in_(source_ids)
                    )
                keyword_rows = (
                    await session.execute(keyword_statement)
                ).mappings().all()
                keyword_ids = [
                    row["id"]
                    for row in sorted(
                        keyword_rows,
                        key=lambda row: (
                            -sum(
                                term.casefold() in row["text"].casefold()
                                for term in terms
                            ),
                            row["id"],
                        ),
                    )
                ]

            vector_ids = [row["id"] for row in vector_rows]
            ranked_ids = rrf_fuse(
                keyword_ids,
                vector_ids,
                limit=limit,
            )
            if not ranked_ids:
                return ()
            rows_result = await session.execute(
                select(
                    self._chunks.c.id,
                    self._chunks.c.source_id,
                    self._chunks.c.text,
                    self._chunks.c.location,
                    self._documents.c.id.label("document_id"),
                    self._documents.c.filename,
                )
                .join(
                    self._documents,
                    self._documents.c.id == self._chunks.c.document_id,
                )
                .where(
                    and_(
                        self._chunks.c.workspace_id == self._workspace_id,
                        self._chunks.c.id.in_(ranked_ids),
                    )
                )
            )
            rows = {
                row["id"]: row
                for row in rows_result.mappings().all()
            }

        vector_ranks = {
            row["id"]: rank
            for rank, row in enumerate(vector_rows, start=1)
        }
        keyword_ranks = {
            chunk_id: rank
            for rank, chunk_id in enumerate(keyword_ids, start=1)
        }
        vector_similarities = {
            row["id"]: min(1.0, max(0.0, 1.0 - float(row["distance"])))
            for row in vector_rows
        }
        return tuple(
            KnowledgeHit(
                text=rows[chunk_id]["text"],
                citation=KnowledgeCitation(
                    source_id=rows[chunk_id]["source_id"],
                    source_name=rows[chunk_id]["source_id"],
                    uri=(
                        f"knowledge://{quote(rows[chunk_id]['source_id'])}/"
                        f"{rows[chunk_id]['document_id']}"
                    ),
                    title=rows[chunk_id]["filename"],
                    location=rows[chunk_id]["location"],
                ),
                score=1.0 / (60 + rank),
                metadata={
                    "document_id": rows[chunk_id]["document_id"],
                    "retrieval_method": "hybrid-vector",
                    "vector_rank": vector_ranks.get(chunk_id),
                    "keyword_rank": keyword_ranks.get(chunk_id),
                    "vector_similarity": vector_similarities.get(chunk_id),
                },
            )
            for rank, chunk_id in enumerate(ranked_ids, start=1)
        )

    async def list_document_chunks(
        self,
        document_id: str,
        *,
        limit: int = 1000,
    ) -> tuple[KnowledgeChunkPreview, ...]:
        self._ensure_open()
        if type(limit) is not int or not 1 <= limit <= 5000:
            raise ValueError("chunk preview limit must be between 1 and 5000")
        async with self._database.session() as session:
            result = await session.execute(
                select(
                    self._chunks.c.id,
                    self._chunks.c.chunk_index,
                    self._chunks.c.text,
                    self._chunks.c.location,
                )
                .join(
                    self._documents,
                    and_(
                        self._documents.c.id == self._chunks.c.document_id,
                        self._documents.c.workspace_id == self._chunks.c.workspace_id,
                    ),
                )
                .where(
                    and_(
                        self._chunks.c.document_id == document_id,
                        self._chunks.c.workspace_id == self._workspace_id,
                        self._documents.c.status == "indexed",
                    )
                )
                .order_by(self._chunks.c.chunk_index)
                .limit(limit)
            )
            rows = result.mappings().all()
            vector_ids: set[str] = set()
            if self._vector_enabled and rows:
                vector_result = await session.execute(
                    text(
                        "SELECT id FROM sec_knowledge_chunks "
                        "WHERE document_id=:document_id "
                        "AND workspace_id=:workspace_id "
                        "AND embedding_vec IS NOT NULL"
                    ),
                    {
                        "document_id": document_id,
                        "workspace_id": self._workspace_id,
                    },
                )
                vector_ids = set(vector_result.scalars().all())
        return tuple(
            KnowledgeChunkPreview(
                id=row["id"],
                chunk_index=row["chunk_index"],
                text=row["text"],
                location=row["location"],
                vector_indexed=row["id"] in vector_ids,
            )
            for row in rows
        )

    async def list_documents(
        self,
        *,
        source_id: str | None = None,
        limit: int = 500,
    ) -> tuple[KnowledgeDocument, ...]:
        self._ensure_open()
        statement = select(self._documents).where(
            self._documents.c.workspace_id == self._workspace_id
        )
        if source_id is not None:
            statement = statement.where(self._documents.c.source_id == source_id)
        statement = statement.order_by(self._documents.c.updated_at.desc()).limit(limit)
        async with self._database.session() as session:
            result = await session.execute(statement)
            rows = result.mappings().all()
        return tuple(KnowledgeDocument(
            id=row["id"],
            source_id=row["source_id"],
            filename=row["filename"],
            content_hash=row["content_hash"],
            status=row["status"],
            chunk_count=row["chunk_count"],
            updated_at=row["updated_at"],
            error=row["error"],
            enabled=bool(row["enabled"]),
        ) for row in rows)

    async def delete_document(self, document_id: str) -> bool:
        self._ensure_open()
        async with self._database.transaction() as session:
            result = await session.execute(
                select(self._documents.c.object_key).where(
                    and_(
                        self._documents.c.id == document_id,
                        self._documents.c.workspace_id == self._workspace_id,
                    )
                )
            )
            object_key = result.scalar_one_or_none()
            if object_key is None:
                return False
            await session.execute(
                delete(self._chunks).where(
                    and_(
                        self._chunks.c.document_id == document_id,
                        self._chunks.c.workspace_id == self._workspace_id,
                    )
                )
            )
            await session.execute(
                delete(self._documents).where(
                    and_(
                        self._documents.c.id == document_id,
                        self._documents.c.workspace_id == self._workspace_id,
                    )
                )
            )
        try:
            await asyncio.to_thread(self._object_store.delete, object_key)
        except Exception as exc:
            raise RuntimeError(
                "document index was deleted but its object could not be removed"
            ) from exc
        return True

    async def set_document_enabled(self, document_id: str, enabled: bool) -> bool:
        self._ensure_open()
        if not isinstance(enabled, bool):
            raise TypeError("document enabled must be a boolean")
        async with self._database.transaction() as session:
            exists = await session.execute(
                select(self._documents.c.id).where(
                    and_(
                        self._documents.c.id == document_id,
                        self._documents.c.workspace_id == self._workspace_id,
                    )
                )
            )
            if exists.scalar_one_or_none() is None:
                return False
            await session.execute(
                update(self._documents)
                .where(
                    and_(
                        self._documents.c.id == document_id,
                        self._documents.c.workspace_id == self._workspace_id,
                    )
                )
                .values(enabled=enabled)
            )
        return True

    async def get_document(self, document_id: str) -> KnowledgeDocument | None:
        self._ensure_open()
        async with self._database.session() as session:
            result = await session.execute(
                select(self._documents).where(
                    and_(
                        self._documents.c.id == document_id,
                        self._documents.c.workspace_id == self._workspace_id,
                    )
                )
            )
            row = result.mappings().one_or_none()
        if row is None:
            return None
        return KnowledgeDocument(
            id=row["id"],
            source_id=row["source_id"],
            filename=row["filename"],
            content_hash=row["content_hash"],
            status=row["status"],
            chunk_count=row["chunk_count"],
            updated_at=row["updated_at"],
            error=row["error"],
            enabled=bool(row["enabled"]),
        )

    async def read_document_content(self, document_id: str) -> bytes:
        self._ensure_open()
        if self._object_store is None:
            raise RuntimeError(
                "database file knowledge requires S3-compatible object storage"
            )
        async with self._database.session() as session:
            result = await session.execute(
                select(self._documents.c.object_key).where(
                    and_(
                        self._documents.c.id == document_id,
                        self._documents.c.workspace_id == self._workspace_id,
                    )
                )
            )
            object_key = result.scalar_one_or_none()
        if object_key is None:
            raise FileNotFoundError(
                f"original knowledge file for {document_id!r} is missing"
            )
        return await asyncio.to_thread(self._object_store.get, object_key)

    async def healthcheck(self) -> None:
        await self.initialize()
        if self._object_store is None:
            raise RuntimeError(
                "database file knowledge requires S3-compatible object storage"
            )
        await asyncio.to_thread(self._object_store.healthcheck)

    async def aclose(self) -> None:
        self._closed = True

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("database knowledge index is closed")


__all__ = ["DatabaseKnowledgeIndex", "KnowledgeBlobStore"]


def _source_filter(
    column_name: str,
    source_ids: tuple[str, ...] | None,
) -> tuple[str, dict[str, str]]:
    if source_ids is None:
        return "", {}
    if not source_ids:
        return "AND 1=0", {}
    parameters = {
        f"source_id_{index}": source_id
        for index, source_id in enumerate(source_ids)
    }
    placeholders = ", ".join(f":{name}" for name in parameters)
    return f"AND {column_name} IN ({placeholders})", parameters
