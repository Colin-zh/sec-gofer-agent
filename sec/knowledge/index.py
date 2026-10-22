"""Workspace-local, versioned document index using SQLite FTS5."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from time import time
from urllib.parse import quote

from sec.knowledge.ingest import SUPPORTED_EXTENSIONS
from sec.knowledge.ingest import (
    KnowledgeIngestionError,
    chunk_sections,
    extract_document,
)
from sec.knowledge.types import KnowledgeCitation, KnowledgeHit
from sec.storage.memory_store._search import fts5_query, keyword_terms


@dataclass(frozen=True)
class KnowledgeDocument:
    id: str
    source_id: str
    filename: str
    content_hash: str
    status: str
    chunk_count: int
    updated_at: float
    error: str | None = None
    enabled: bool = True


@dataclass(frozen=True)
class KnowledgeChunkPreview:
    id: str
    chunk_index: int
    text: str
    location: str | None = None
    vector_indexed: bool = False


@dataclass(frozen=True)
class IndexingResult:
    document_id: str
    status: str
    chunk_count: int
    unchanged: bool = False
    error: str | None = None


class KnowledgeIndex:
    """Store versioned document chunks and perform bounded lexical retrieval."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self._lock = asyncio.Lock()
        self._closed = False

    @property
    def retrieval_mode(self) -> str:
        return "keyword"

    async def initialize(self) -> None:
        await asyncio.to_thread(self._initialize_sync)

    async def ingest(
        self,
        *,
        source_id: str,
        filename: str,
        content: bytes,
    ) -> IndexingResult:
        if self._closed:
            raise RuntimeError("knowledge index is closed")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", source_id):
            raise ValueError("knowledge source id is invalid")
        safe_name = Path(filename).name
        if not safe_name:
            raise ValueError("knowledge filename must not be empty")
        if Path(safe_name).suffix.casefold() not in SUPPORTED_EXTENSIONS:
            raise KnowledgeIngestionError("unsupported knowledge file type")
        async with self._lock:
            return await asyncio.to_thread(
                self._ingest_sync,
                source_id,
                safe_name,
                content,
            )

    async def search(
        self,
        query: str,
        *,
        limit: int = 5,
        source_ids: Sequence[str] | None = None,
    ) -> tuple[KnowledgeHit, ...]:
        if self._closed:
            raise RuntimeError("knowledge index is closed")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("knowledge query must not be empty")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("knowledge result limit must be between 1 and 100")
        return await asyncio.to_thread(
            self._search_sync,
            query,
            limit,
            tuple(source_ids) if source_ids is not None else None,
        )

    async def list_documents(
        self,
        *,
        source_id: str | None = None,
        limit: int = 500,
    ) -> tuple[KnowledgeDocument, ...]:
        if self._closed:
            raise RuntimeError("knowledge index is closed")
        return await asyncio.to_thread(self._list_documents_sync, source_id, limit)

    async def list_document_chunks(
        self,
        document_id: str,
        *,
        limit: int = 1000,
    ) -> tuple[KnowledgeChunkPreview, ...]:
        if self._closed:
            raise RuntimeError("knowledge index is closed")
        if type(limit) is not int or not 1 <= limit <= 5000:
            raise ValueError("chunk preview limit must be between 1 and 5000")
        return await asyncio.to_thread(
            self._list_document_chunks_sync,
            document_id,
            limit,
        )

    async def delete_document(self, document_id: str) -> bool:
        if self._closed:
            raise RuntimeError("knowledge index is closed")
        return await asyncio.to_thread(self._delete_document_sync, document_id)

    async def read_document_content(self, document_id: str) -> bytes:
        if self._closed:
            raise RuntimeError("knowledge index is closed")
        return await asyncio.to_thread(self._read_document_content_sync, document_id)

    async def set_document_enabled(self, document_id: str, enabled: bool) -> bool:
        if self._closed:
            raise RuntimeError("knowledge index is closed")
        if not isinstance(enabled, bool):
            raise TypeError("document enabled must be a boolean")
        return await asyncio.to_thread(
            self._set_document_enabled_sync,
            document_id,
            enabled,
        )

    async def get_document(self, document_id: str) -> KnowledgeDocument | None:
        if self._closed:
            raise RuntimeError("knowledge index is closed")
        return await asyncio.to_thread(self._get_document_sync, document_id)

    async def aclose(self) -> None:
        self._closed = True

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        connection = sqlite3.connect(self.path, timeout=10)
        os.chmod(self.path, 0o600)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize_sync(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS knowledge_documents (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    content_hash TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL,
                    error TEXT,
                    file_path TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    UNIQUE(source_id, filename)
                );
                CREATE TABLE IF NOT EXISTS knowledge_chunks (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    document_id TEXT NOT NULL REFERENCES knowledge_documents(id)
                        ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    location TEXT,
                    UNIQUE(document_id, chunk_index)
                );
                CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_source
                    ON knowledge_chunks(source_id, document_id);
                """
            )
            self._ensure_fts(connection)
            self._ensure_enabled_column(connection)

    @staticmethod
    def _ensure_enabled_column(connection: sqlite3.Connection) -> None:
        """幂等补齐旧库缺失的 enabled 列。"""
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(knowledge_documents)")
        }
        if "enabled" not in columns:
            connection.execute(
                "ALTER TABLE knowledge_documents "
                "ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1"
            )

    @staticmethod
    def _ensure_fts(connection: sqlite3.Connection) -> bool:
        try:
            connection.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts "
                "USING fts5(chunk_id UNINDEXED, text)"
            )
            return True
        except sqlite3.OperationalError as exc:
            if "fts5" not in str(exc).casefold():
                raise
            return False

    @staticmethod
    def _fts_available(connection: sqlite3.Connection) -> bool:
        return connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='knowledge_chunks_fts'"
        ).fetchone() is not None

    def _ingest_sync(
        self,
        source_id: str,
        filename: str,
        content: bytes,
    ) -> IndexingResult:
        self._initialize_sync()
        document_id = hashlib.sha256(
            f"{source_id}\x00{filename.casefold()}".encode("utf-8")
        ).hexdigest()
        content_hash = hashlib.sha256(content).hexdigest()
        previous_status = "failed"
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT * FROM knowledge_documents WHERE source_id=? AND filename=?",
                (source_id, filename),
            ).fetchone()
            if (
                existing is not None
                and existing["content_hash"] == content_hash
                and existing["status"] == "indexed"
            ):
                return IndexingResult(
                    existing["id"],
                    "indexed",
                    existing["chunk_count"],
                    unchanged=True,
                )
            if existing is not None:
                document_id = existing["id"]
                previous_status = existing["status"]
            connection.execute(
                """
                INSERT INTO knowledge_documents
                    (id, source_id, filename, content_hash, status, chunk_count, updated_at)
                VALUES (?, ?, ?, '', 'processing', 0, ?)
                ON CONFLICT(source_id, filename) DO UPDATE SET
                    status='processing', updated_at=excluded.updated_at, error=NULL
                """,
                (document_id, source_id, filename, time()),
            )

        try:
            sections = extract_document(filename, content)
            chunks = chunk_sections(sections)
        except KnowledgeIngestionError as exc:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT id, chunk_count FROM knowledge_documents "
                    "WHERE source_id=? AND filename=?",
                    (source_id, filename),
                ).fetchone()
                status = (
                    "indexed"
                    if row is not None and row["chunk_count"] and previous_status == "indexed"
                    else "failed"
                )
                connection.execute(
                    "UPDATE knowledge_documents SET status=?, error=?, updated_at=? "
                    "WHERE source_id=? AND filename=?",
                    (status, str(exc), time(), source_id, filename),
                )
            return IndexingResult(document_id, status, 0, error=str(exc))

        file_path = self._document_path(source_id, document_id, filename)
        temporary = file_path.with_name(f".{file_path.name}.tmp")
        try:
            file_path.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(file_path.parent, 0o700)
            temporary.write_bytes(content)
            os.chmod(temporary, 0o600)
            temporary.replace(file_path)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            error = f"could not store original knowledge file: {type(exc).__name__}: {exc}"
            with self._connect() as connection:
                connection.execute(
                    "UPDATE knowledge_documents SET status=?, error=?, updated_at=? "
                    "WHERE source_id=? AND filename=?",
                    (
                        "indexed" if previous_status == "indexed" else "failed",
                        error,
                        time(),
                        source_id,
                        filename,
                    ),
                )
            return IndexingResult(document_id, "failed", 0, error=error)

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            old_chunk_ids = [
                row["id"] for row in connection.execute(
                    "SELECT id FROM knowledge_chunks WHERE document_id=?",
                    (document_id,),
                )
            ]
            if old_chunk_ids:
                connection.executemany(
                    "DELETE FROM knowledge_chunks_fts WHERE chunk_id=?",
                    ((chunk_id,) for chunk_id in old_chunk_ids),
                )
            connection.execute(
                "DELETE FROM knowledge_chunks WHERE document_id=?",
                (document_id,),
            )
            for chunk in chunks:
                chunk_id = hashlib.sha256(
                    f"{document_id}\x00{content_hash}\x00{chunk.index}".encode("utf-8")
                ).hexdigest()
                connection.execute(
                    "INSERT INTO knowledge_chunks "
                    "(id, source_id, document_id, chunk_index, text, location) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        chunk_id, source_id, document_id, chunk.index,
                        chunk.text, chunk.location,
                    ),
                )
                if self._fts_available(connection):
                    connection.execute(
                        "INSERT INTO knowledge_chunks_fts(chunk_id, text) VALUES (?, ?)",
                        (chunk_id, chunk.text),
                    )
            connection.execute(
                "UPDATE knowledge_documents SET content_hash=?, status='indexed', "
                "chunk_count=?, updated_at=?, error=NULL, file_path=? WHERE id=?",
                (content_hash, len(chunks), time(), str(file_path), document_id),
            )
        return IndexingResult(document_id, "indexed", len(chunks))

    def _search_sync(
        self,
        query: str,
        limit: int,
        source_ids: tuple[str, ...] | None,
    ) -> tuple[KnowledgeHit, ...]:
        terms = keyword_terms(query)
        fts_query = fts5_query(query)
        if not terms:
            return ()
        self._initialize_sync()
        with self._connect() as connection:
            source_clause = ""
            parameters: list[object] = []
            if source_ids is not None:
                if not source_ids:
                    return ()
                source_clause = (
                    " AND c.source_id IN (" + ",".join("?" for _ in source_ids) + ")"
                )
                parameters.extend(source_ids)
            if fts_query and self._fts_available(connection):
                try:
                    rows = connection.execute(
                        """
                        SELECT c.id, c.document_id, c.source_id, c.text, c.location, d.filename,
                               bm25(knowledge_chunks_fts) AS rank
                        FROM knowledge_chunks_fts
                        JOIN knowledge_chunks c ON c.id=knowledge_chunks_fts.chunk_id
                        JOIN knowledge_documents d ON d.id=c.document_id
                        WHERE knowledge_chunks_fts MATCH ? AND d.status='indexed'
                        AND d.enabled=1
                        """ + source_clause + " ORDER BY rank LIMIT ?",
                        (fts_query, *parameters, limit),
                    ).fetchall()
                except sqlite3.OperationalError as exc:
                    if "fts5" not in str(exc).casefold():
                        raise
                    rows = []
                if rows:
                    return tuple(self._row_to_hit(row) for row in rows)

            like_clause = " OR ".join("lower(c.text) LIKE ?" for _ in terms)
            rows = connection.execute(
                """
                SELECT c.id, c.document_id, c.source_id, c.text, c.location, d.filename,
                       0.0 AS rank
                FROM knowledge_chunks c
                JOIN knowledge_documents d ON d.id=c.document_id
                WHERE d.status='indexed' AND d.enabled=1 AND (""" + like_clause + ")"
                + source_clause + " LIMIT ?",
                (*[f"%{term}%" for term in terms], *parameters, limit),
            ).fetchall()
            return tuple(self._row_to_hit(row) for row in rows)

    @staticmethod
    def _row_to_hit(row: sqlite3.Row) -> KnowledgeHit:
        source_id = row["source_id"]
        document_id = row["document_id"]
        location = row["location"]
        title = row["filename"]
        return KnowledgeHit(
            text=row["text"],
            citation=KnowledgeCitation(
                source_id=source_id,
                source_name=source_id,
                uri=f"knowledge://{quote(source_id)}/{document_id}",
                title=title,
                location=location,
            ),
            score=1.0 / (1.0 + abs(float(row["rank"] or 0.0))),
            metadata={"document_id": document_id},
        )

    def _list_documents_sync(
        self,
        source_id: str | None,
        limit: int,
    ) -> tuple[KnowledgeDocument, ...]:
        if type(limit) is not int or not 1 <= limit <= 2000:
            raise ValueError("document list limit must be between 1 and 2000")
        self._initialize_sync()
        with self._connect() as connection:
            if source_id is None:
                rows = connection.execute(
                    "SELECT * FROM knowledge_documents ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM knowledge_documents WHERE source_id=? "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (source_id, limit),
                ).fetchall()
        return tuple(
            KnowledgeDocument(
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
            for row in rows
        )

    def _list_document_chunks_sync(
        self,
        document_id: str,
        limit: int,
    ) -> tuple[KnowledgeChunkPreview, ...]:
        self._initialize_sync()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT c.id, c.chunk_index, c.text, c.location
                FROM knowledge_chunks AS c
                JOIN knowledge_documents AS d ON d.id=c.document_id
                WHERE c.document_id=? AND d.status='indexed'
                ORDER BY c.chunk_index
                LIMIT ?
                """,
                (document_id, limit),
            ).fetchall()
        return tuple(
            KnowledgeChunkPreview(
                id=row["id"],
                chunk_index=row["chunk_index"],
                text=row["text"],
                location=row["location"],
            )
            for row in rows
        )

    def _delete_document_sync(self, document_id: str) -> bool:
        self._initialize_sync()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT file_path FROM knowledge_documents WHERE id=?",
                (document_id,),
            ).fetchone()
            if row is None:
                return False
            chunk_ids = [
                row["id"] for row in connection.execute(
                    "SELECT id FROM knowledge_chunks WHERE document_id=?",
                    (document_id,),
                )
            ]
            if chunk_ids:
                connection.executemany(
                    "DELETE FROM knowledge_chunks_fts WHERE chunk_id=?",
                    ((chunk_id,) for chunk_id in chunk_ids),
                )
            cursor = connection.execute(
                "DELETE FROM knowledge_documents WHERE id=?",
                (document_id,),
            )
        if cursor.rowcount > 0 and row["file_path"]:
            try:
                Path(row["file_path"]).unlink(missing_ok=True)
            except OSError as exc:
                raise RuntimeError(
                    f"document index removed but original file cleanup failed: {exc}"
                ) from exc
        return cursor.rowcount > 0

    def _read_document_content_sync(self, document_id: str) -> bytes:
        self._initialize_sync()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT file_path FROM knowledge_documents WHERE id=?",
                (document_id,),
            ).fetchone()
        if row is None or not row["file_path"]:
            raise FileNotFoundError(f"original knowledge file for {document_id!r} is missing")
        path = Path(row["file_path"]).resolve()
        files_root = (self.path.parent / "files").resolve()
        if not path.is_relative_to(files_root) or not path.is_file():
            raise RuntimeError("indexed document path is outside the knowledge file store")
        return path.read_bytes()

    def _set_document_enabled_sync(self, document_id: str, enabled: bool) -> bool:
        self._initialize_sync()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE knowledge_documents SET enabled=? WHERE id=?",
                (1 if enabled else 0, document_id),
            )
        return cursor.rowcount > 0

    def _get_document_sync(self, document_id: str) -> KnowledgeDocument | None:
        self._initialize_sync()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM knowledge_documents WHERE id=?",
                (document_id,),
            ).fetchone()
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

    def _document_path(self, source_id: str, document_id: str, filename: str) -> Path:
        suffix = Path(filename).suffix.casefold()
        return self.path.parent / "files" / source_id / f"{document_id}{suffix}"


__all__ = ["IndexingResult", "KnowledgeDocument", "KnowledgeIndex"]
