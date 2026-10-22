"""Workspace-level knowledge orchestration shared by the Client and Desktop."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sec.config import KnowledgeObjectStorageSettings
from sec._types.embedding import Embedder
from sec.integrations.mcp import MCPManager
from sec.knowledge.database_index import DatabaseKnowledgeIndex
from sec.knowledge.index import (
    IndexingResult,
    KnowledgeChunkPreview,
    KnowledgeDocument,
    KnowledgeIndex,
)
from sec.knowledge.ingest import DocumentSection, extract_document
from sec.knowledge.object_store import KnowledgeObjectStore
from sec.knowledge.sources import (
    DatabaseKnowledgeSource,
    DatabaseTableSchema,
    TablePreview,
)
from sec.knowledge.types import KnowledgeHit, KnowledgeQueryResult
from sec.knowledge.workspace import (
    KnowledgeSourceConfig,
    WorkspaceKnowledgeConfig,
    knowledge_config_path,
    load_workspace_knowledge,
    save_workspace_knowledge,
)


_DEFAULT_TOP_K = 5
_DEFAULT_TOKEN_BUDGET = 4096
_DEFAULT_FILE_SOURCE_ID = "files"
_DEFAULT_FILE_SOURCE_NAME = "文件知识库"


@dataclass(frozen=True)
class DocumentPreview:
    """Original text sections plus the indexed chunk boundaries for one file."""

    filename: str
    sections: tuple[DocumentSection, ...]
    chunks: tuple[KnowledgeChunkPreview, ...]


class KnowledgeService:
    """Manage one workspace's file index, source bindings, and retrieval policy."""

    def __init__(
        self,
        workspace: Path,
        *,
        mcp_manager: Callable[[], MCPManager | None] | None = None,
        storage_mode: Literal["in_memory", "database"] = "in_memory",
        database=None,
        object_storage: KnowledgeObjectStorageSettings | None = None,
        embedder: Embedder | None = None,
        vector_dim: int = 1536,
    ) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self._object_storage_settings = object_storage
        self._object_store: KnowledgeObjectStore | None = None
        if storage_mode == "database":
            if database is None:
                raise ValueError("database knowledge mode requires a configured Database")
            index: KnowledgeIndex | DatabaseKnowledgeIndex = DatabaseKnowledgeIndex(
                database,
                self.workspace,
                object_store=self._object_store,
                embedder=embedder,
                vector_dim=vector_dim,
            )
        elif storage_mode == "in_memory":
            index = KnowledgeIndex(self.workspace / ".sec" / "knowledge" / "index.sqlite3")
        else:
            raise ValueError(f"unsupported knowledge storage mode: {storage_mode}")
        self._index = index
        self._mcp_manager = mcp_manager or (lambda: None)
        self._config = WorkspaceKnowledgeConfig()
        self._database_sources: dict[str, DatabaseKnowledgeSource] = {}
        self._initialized = False
        self._lock = asyncio.Lock()
        self._closed = False

    @property
    def config(self) -> WorkspaceKnowledgeConfig:
        return self._config

    @property
    def retrieval_mode(self) -> str:
        return getattr(self._index, "retrieval_mode", "keyword")

    async def initialize(self) -> None:
        if self._closed:
            raise RuntimeError("knowledge service is closed")
        async with self._lock:
            if self._initialized:
                return
            if isinstance(self._index, DatabaseKnowledgeIndex):
                await self._index.initialize()
                has_config = await self._index.has_config()
                database_config = await self._index.load_config()
                if self._has_local_knowledge_state():
                    self._config = await self._migrate_local_knowledge(
                        database_config if has_config else None
                    )
                else:
                    self._config = database_config
            else:
                self._config = load_workspace_knowledge(self.workspace)
                await self._index.initialize()
            self._initialized = True

    def _has_local_knowledge_state(self) -> bool:
        legacy_index = self.workspace / ".sec" / "knowledge"
        return knowledge_config_path(self.workspace).exists() or legacy_index.exists()

    async def _migrate_local_knowledge(
        self,
        database_config: WorkspaceKnowledgeConfig | None,
    ) -> WorkspaceKnowledgeConfig:
        legacy_directory = self.workspace / ".sec" / "knowledge"
        if legacy_directory.is_symlink():
            raise RuntimeError(
                "legacy local knowledge directory must not be a symbolic link"
            )
        legacy_config = load_workspace_knowledge(self.workspace)
        legacy_config_path = knowledge_config_path(self.workspace)
        if (
            database_config is not None
            and legacy_config_path.exists()
            and legacy_config != database_config
        ):
            raise RuntimeError(
                "local knowledge configuration differs from the database copy; "
                "resolve or migrate it explicitly before using database mode"
            )
        config = database_config or legacy_config
        if any(source.kind == "file_kb" for source in config.sources):
            try:
                self._ensure_object_store()
            except (RuntimeError, ValueError) as exc:
                raise RuntimeError(
                    "local knowledge files must be migrated to S3 before database "
                    "mode can start; configure S3 and install the knowledge extra"
                ) from exc

        local_index_path = self.workspace / ".sec" / "knowledge" / "index.sqlite3"
        local_files_path = self.workspace / ".sec" / "knowledge" / "files"
        if local_index_path.is_symlink():
            raise RuntimeError("legacy local knowledge index must not be a symbolic link")
        if local_files_path.exists() and not local_index_path.is_file():
            raise RuntimeError(
                "legacy knowledge files exist without an index; recover or migrate "
                "them explicitly before using database mode"
            )
        if local_index_path.exists():
            local_index = KnowledgeIndex(local_index_path)
            await local_index.initialize()
            try:
                documents = await local_index.list_documents()
                file_source_ids = {
                    source.id for source in config.sources if source.kind == "file_kb"
                }
                orphaned = {
                    document.source_id for document in documents
                } - file_source_ids
                if orphaned:
                    raise RuntimeError(
                        "local knowledge index contains documents without a matching "
                        "file knowledge source: " + ", ".join(sorted(orphaned))
                    )
                for document in documents:
                    content = await local_index.read_document_content(document.id)
                    result = await self._index.ingest(
                        source_id=document.source_id,
                        filename=document.filename,
                        content=content,
                    )
                    if result.status != "indexed":
                        raise RuntimeError(
                            result.error or f"could not migrate {document.filename}"
                        )
            finally:
                await local_index.aclose()

        if database_config is None:
            await self._index.save_config(config)
        await asyncio.to_thread(
            _remove_legacy_knowledge_files,
            legacy_directory,
            knowledge_config_path(self.workspace),
        )
        return config

    async def save_config(self, config: WorkspaceKnowledgeConfig) -> None:
        if self._closed:
            raise RuntimeError("knowledge service is closed")
        if not self._initialized:
            await self.initialize()
        async with self._lock:
            if isinstance(self._index, DatabaseKnowledgeIndex):
                if (
                    any(source.kind == "file_kb" for source in config.sources)
                ):
                    self._ensure_object_store()
                await self._index.save_config(config)
            else:
                save_workspace_knowledge(self.workspace, config)
            await self._close_database_sources()
            self._config = config
            self._initialized = True

    async def create_source(self, source: KnowledgeSourceConfig) -> WorkspaceKnowledgeConfig:
        if not self._initialized:
            await self.initialize()
        if any(existing.id == source.id for existing in self._config.sources):
            raise ValueError(f"knowledge source {source.id!r} already exists")
        updated = WorkspaceKnowledgeConfig(
            sources=(*self._config.sources, source),
        )
        await self.save_config(updated)
        return updated

    async def remove_source(self, source_id: str) -> bool:
        if not self._initialized:
            await self.initialize()
        source = next(
            (item for item in self._config.sources if item.id == source_id),
            None,
        )
        if source is None:
            return False
        if source.kind == "file_kb":
            if isinstance(self._index, DatabaseKnowledgeIndex):
                self._ensure_object_store()
            documents = await self._index.list_documents(source_id=source_id)
            for document in documents:
                await self._index.delete_document(document.id)
        updated = WorkspaceKnowledgeConfig(
            sources=tuple(item for item in self._config.sources if item.id != source_id),
        )
        await self.save_config(updated)
        return True

    async def ensure_file_source(self) -> str:
        """Return the id of the implicit file knowledge base, creating it on demand.

        文件知识库不再需要用户手工「新建」；上传文件时若尚无 file_kb 来源，
        自动创建一个默认来源，所有文件统一归入其中。
        """
        if not self._initialized:
            await self.initialize()
        existing = next(
            (source for source in self._config.sources if source.kind == "file_kb"),
            None,
        )
        if existing is not None:
            return existing.id
        source = KnowledgeSourceConfig(
            id=_DEFAULT_FILE_SOURCE_ID,
            name=_DEFAULT_FILE_SOURCE_NAME,
            kind="file_kb",
            enabled=True,
            settings={},
        )
        await self.save_config(WorkspaceKnowledgeConfig(
            sources=(*self._config.sources, source),
        ))
        return source.id

    async def upload_document(
        self,
        source_id: str,
        filename: str,
        content: bytes,
    ) -> IndexingResult:
        if not self._initialized:
            await self.initialize()
        source = self._source_config(source_id)
        if source.kind != "file_kb":
            raise ValueError("documents can only be uploaded to a file knowledge base")
        if isinstance(self._index, DatabaseKnowledgeIndex):
            self._ensure_object_store()
        return await self._index.ingest(
            source_id=source_id,
            filename=filename,
            content=content,
        )

    async def list_documents(
        self,
        source_id: str | None = None,
    ) -> tuple[KnowledgeDocument, ...]:
        if not self._initialized:
            await self.initialize()
        if source_id is not None:
            source = self._source_config(source_id)
            if source.kind != "file_kb":
                raise ValueError("documents are only available for file knowledge bases")
        return await self._index.list_documents(source_id=source_id)

    async def list_document_chunks(
        self,
        document_id: str,
        *,
        limit: int = 20,
    ) -> tuple[KnowledgeChunkPreview, ...]:
        if not self._initialized:
            await self.initialize()
        return await self._index.list_document_chunks(document_id, limit=limit)

    async def preview_source(
        self,
        source_id: str,
        query: str,
        *,
        limit: int = 5,
    ) -> KnowledgeQueryResult:
        if not self._initialized:
            await self.initialize()
        if not isinstance(query, str) or not query.strip():
            raise ValueError("knowledge preview query must not be empty")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("knowledge preview limit must be between 1 and 100")
        source_config = self._source_config(source_id)
        adapter = None
        try:
            if source_config.kind == "file_kb":
                hits = await self._index.search(
                    query,
                    limit=limit,
                    source_ids=(source_id,),
                )
            else:
                adapter = self._adapter(source_config)
                await adapter.healthcheck()
                hits = await adapter.search(query, limit=limit)
        except Exception as exc:
            return KnowledgeQueryResult(
                status="failed",
                errors=(f"{source_config.name}: {type(exc).__name__}: {exc}",),
            )
        finally:
            if adapter is not None:
                await adapter.aclose()
        return KnowledgeQueryResult(
            status="ok" if hits else "empty",
            hits=tuple(hits),
        )

    async def delete_document(self, document_id: str) -> bool:
        if not self._initialized:
            await self.initialize()
        if isinstance(self._index, DatabaseKnowledgeIndex):
            self._ensure_object_store()
        return await self._index.delete_document(document_id)

    async def set_document_enabled(self, document_id: str, enabled: bool) -> bool:
        if not self._initialized:
            await self.initialize()
        return await self._index.set_document_enabled(document_id, enabled)

    async def get_document(self, document_id: str) -> KnowledgeDocument | None:
        if not self._initialized:
            await self.initialize()
        return await self._index.get_document(document_id)

    async def read_document_content(self, document_id: str) -> bytes:
        if not self._initialized:
            await self.initialize()
        if isinstance(self._index, DatabaseKnowledgeIndex):
            self._ensure_object_store()
        return await self._index.read_document_content(document_id)

    async def preview_document(self, document_id: str) -> DocumentPreview:
        if not self._initialized:
            await self.initialize()
        document = await self._index.get_document(document_id)
        if document is None:
            raise KeyError(f"knowledge document {document_id!r} is not indexed")
        content = await self.read_document_content(document_id)
        sections = extract_document(document.filename, content)
        chunks = await self._index.list_document_chunks(document_id)
        return DocumentPreview(
            filename=document.filename,
            sections=sections,
            chunks=chunks,
        )

    async def test_source(self, source_id: str) -> None:
        if not self._initialized:
            await self.initialize()
        source_config = self._source_config(source_id)
        if source_config.kind == "file_kb":
            if isinstance(self._index, DatabaseKnowledgeIndex):
                self._ensure_object_store()
                await self._index.healthcheck()
            return
        source = self._adapter(source_config)
        try:
            await source.healthcheck()
        finally:
            await source.aclose()

    async def set_source_enabled(self, source_id: str, enabled: bool) -> bool:
        if not self._initialized:
            await self.initialize()
        if not isinstance(enabled, bool):
            raise TypeError("source enabled must be a boolean")
        updated_sources = []
        found = False
        for item in self._config.sources:
            if item.id == source_id:
                found = True
                updated_sources.append(KnowledgeSourceConfig(
                    id=item.id,
                    name=item.name,
                    kind=item.kind,
                    enabled=enabled,
                    settings=item.settings,
                ))
            else:
                updated_sources.append(item)
        if not found:
            return False
        await self.save_config(
            WorkspaceKnowledgeConfig(sources=tuple(updated_sources))
        )
        return True

    async def list_source_schema(
        self,
        source_id: str,
    ) -> tuple[DatabaseTableSchema, ...]:
        if not self._initialized:
            await self.initialize()
        source = self._adapter(self._source_config(source_id))
        try:
            await source.healthcheck()
            return await source.list_schema()
        finally:
            await source.aclose()

    async def preview_table(
        self,
        source_id: str,
        table_name: str,
        *,
        limit: int = 20,
    ) -> TablePreview:
        if not self._initialized:
            await self.initialize()
        source = self._adapter(self._source_config(source_id))
        try:
            await source.healthcheck()
            return await source.preview_table(table_name, limit=limit)
        finally:
            await source.aclose()

    async def search(
        self,
        query: str,
        *,
        source_ids: tuple[str, ...] | None = None,
        limit: int | None = None,
    ) -> KnowledgeQueryResult:
        if self._closed:
            raise RuntimeError("knowledge service is closed")
        await self.initialize()
        if not isinstance(query, str) or not query.strip():
            raise ValueError("knowledge query must not be empty")
        result_limit = _DEFAULT_TOP_K if limit is None else limit
        if type(result_limit) is not int or not 1 <= result_limit <= 100:
            raise ValueError("knowledge result limit must be between 1 and 100")

        allowed_ids = {
            source.id
            for source in self._config.sources
            if source.enabled
        }
        selected_ids = allowed_ids if source_ids is None else allowed_ids.intersection(source_ids)
        if not selected_ids:
            return KnowledgeQueryResult(status="empty")

        hits: list[KnowledgeHit] = []
        errors: list[str] = []
        file_ids = tuple(
            source.id
            for source in self._config.sources
            if source.id in selected_ids and source.kind == "file_kb"
        )
        if file_ids:
            try:
                hits.extend(await self._index.search(
                    query,
                    limit=result_limit,
                    source_ids=file_ids,
                ))
            except Exception as exc:
                errors.append(f"file index: {type(exc).__name__}: {exc}")

        external_sources = [
            source
            for source in self._config.sources
            if source.id in selected_ids and source.kind != "file_kb"
        ]
        for source_config in external_sources:
            adapter = None
            try:
                adapter = self._adapter(source_config)
                await adapter.healthcheck()
                hits.extend(await adapter.search(query, limit=result_limit))
            except Exception as exc:
                errors.append(
                    f"{source_config.name}: {type(exc).__name__}: {exc}"
                )
            finally:
                if adapter is not None:
                    await adapter.aclose()

        ordered = sorted(
            hits,
            key=lambda hit: (hit.score, hit.citation.source_id, hit.citation.uri),
            reverse=True,
        )[:result_limit]
        ordered = _fit_hits_to_budget(ordered, _DEFAULT_TOKEN_BUDGET)
        if errors:
            return KnowledgeQueryResult(
                status="failed",
                hits=tuple(ordered),
                errors=tuple(errors),
            )
        if not ordered:
            return KnowledgeQueryResult(status="empty")
        return KnowledgeQueryResult(status="ok", hits=tuple(ordered))

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._close_database_sources()
        await self._index.aclose()

    def _source_config(self, source_id: str) -> KnowledgeSourceConfig:
        source = next(
            (item for item in self._config.sources if item.id == source_id),
            None,
        )
        if source is None:
            raise KeyError(f"knowledge source {source_id!r} is not configured")
        return source

    def _ensure_object_store(self) -> None:
        if self._object_store is not None:
            return
        settings = self._object_storage_settings
        if settings is None or not settings.bucket:
            raise RuntimeError(
                "database file knowledge requires SEC_KNOWLEDGE_S3_BUCKET"
            )
        self._object_store = KnowledgeObjectStore(settings)
        if isinstance(self._index, DatabaseKnowledgeIndex):
            self._index.set_object_store(self._object_store)

    def _adapter(self, source: KnowledgeSourceConfig):
        if source.kind == "database":
            adapter = self._database_sources.get(source.id)
            if adapter is None:
                adapter = DatabaseKnowledgeSource(source)
                self._database_sources[source.id] = adapter
            return adapter
        raise ValueError(f"source {source.id!r} is not an external source")

    async def _close_database_sources(self) -> None:
        sources = tuple(self._database_sources.values())
        self._database_sources.clear()
        for source in sources:
            await source.aclose()


def _fit_hits_to_budget(
    hits: list[KnowledgeHit],
    token_budget: int,
) -> list[KnowledgeHit]:
    """Apply a conservative text-only token estimate to retrieved evidence."""
    remaining = float(token_budget)
    bounded: list[KnowledgeHit] = []
    for hit in hits:
        cost = lambda character: 1.0 if ord(character) > 127 else 0.25
        estimated = sum(cost(character) for character in hit.text)
        if estimated <= remaining:
            bounded.append(hit)
            remaining -= estimated
            continue
        if remaining <= 0:
            break
        text: list[str] = []
        for character in hit.text:
            character_cost = cost(character)
            if character_cost > remaining:
                break
            text.append(character)
            remaining -= character_cost
        clipped = "".join(text).rstrip()
        if clipped:
            bounded.append(KnowledgeHit(
                text=clipped,
                citation=hit.citation,
                score=hit.score,
                metadata=hit.metadata,
            ))
        break
    return bounded


def _remove_legacy_knowledge_files(knowledge_dir: Path, config_path: Path) -> None:
    """Remove only the dedicated legacy knowledge store after migration succeeds."""
    if knowledge_dir.is_symlink() or (knowledge_dir.exists() and not knowledge_dir.is_dir()):
        knowledge_dir.unlink()
    elif knowledge_dir.is_dir():
        entries = sorted(
            knowledge_dir.rglob("*"),
            key=lambda path: len(path.parts),
            reverse=True,
        )
        for path in entries:
            if path.is_symlink() or not path.is_dir():
                path.unlink()
            else:
                path.rmdir()
        knowledge_dir.rmdir()
    config_path.unlink(missing_ok=True)


__all__ = ["DocumentPreview", "KnowledgeService"]
