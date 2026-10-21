"""Read-only adapters for SQL knowledge sources and DataLink MCP servers."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

from sqlalchemy import MetaData, String, or_, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from sec.integrations.mcp import MCPManager
from sec.knowledge.types import KnowledgeCitation, KnowledgeHit
from sec.knowledge.workspace import KnowledgeSourceConfig
from sec.storage.memory_store._search import keyword_terms
from sec.tools.tool import ToolOutput


class KnowledgeSourceError(RuntimeError):
    """A configured knowledge source could not return usable read-only results."""


class DatabaseKnowledgeSource:
    """Live-search an explicit table allowlist through a read-only SQL account."""

    kind = "database"

    def __init__(self, config: KnowledgeSourceConfig) -> None:
        if config.kind != "database":
            raise TypeError("DatabaseKnowledgeSource requires a database source")
        self.source_id = config.id
        self.source_name = config.name
        self._url_env = str(config.settings["url_env"])
        self._allowed_tables = tuple(config.settings["tables"])
        self._engine: AsyncEngine | None = None
        self._metadata = MetaData()
        self._initialized = False

    async def _get_engine(self) -> AsyncEngine:
        if self._engine is not None:
            return self._engine
        url = os.environ.get(self._url_env)
        if not url:
            raise KnowledgeSourceError(
                f"database source {self.source_id!r} requires environment variable "
                f"{self._url_env}"
            )
        self._engine = create_async_engine(url, pool_pre_ping=True)
        return self._engine

    async def _reflect(self) -> None:
        if self._initialized:
            return
        engine = await self._get_engine()
        async with engine.connect() as connection:
            async with connection.begin():
                await _set_transaction_read_only(connection)
                await connection.run_sync(
                    lambda sync_connection: self._metadata.reflect(
                        bind=sync_connection,
                        only=list(self._allowed_tables),
                        views=True,
                    )
                )
        missing = set(self._allowed_tables) - set(self._metadata.tables)
        if missing:
            raise KnowledgeSourceError(
                f"database source {self.source_id!r} cannot access allowlisted tables: "
                + ", ".join(sorted(missing))
            )
        self._initialized = True

    async def healthcheck(self) -> None:
        await self._reflect()
        engine = await self._get_engine()
        async with engine.connect() as connection:
            async with connection.begin():
                await _set_transaction_read_only(connection)
                await connection.execute(text("SELECT 1"))

    async def search(
        self,
        query: str,
        *,
        limit: int,
        filters: Mapping[str, object] | None = None,
    ) -> Sequence[KnowledgeHit]:
        del filters
        terms = keyword_terms(query)
        if not terms:
            return ()
        await self._reflect()
        engine = await self._get_engine()
        hits: list[KnowledgeHit] = []
        async with engine.connect() as connection:
            async with connection.begin():
                await _set_transaction_read_only(connection)
                for table_name in self._allowed_tables:
                    table = self._metadata.tables[table_name]
                    text_columns = [
                        column for column in table.columns
                        if isinstance(column.type, String)
                    ]
                    if not text_columns:
                        continue
                    predicate = or_(*(
                        column.ilike(f"%{term}%")
                        for column in text_columns
                        for term in terms
                    ))
                    rows = (
                        await connection.execute(
                            select(table).where(predicate).limit(limit - len(hits))
                        )
                    ).mappings().all()
                    for row in rows:
                        rendered = "\n".join(
                            f"{key}: {value}"
                            for key, value in row.items()
                            if value is not None
                        )
                        primary_key = {
                            column.name: row[column.name]
                            for column in table.primary_key.columns
                        }
                        row_ref = json.dumps(
                            primary_key or {"row": len(hits) + 1},
                            ensure_ascii=False,
                            default=str,
                            sort_keys=True,
                        )
                        hits.append(KnowledgeHit(
                            text=rendered,
                            citation=KnowledgeCitation(
                                source_id=self.source_id,
                                source_name=self.source_name,
                                uri=(
                                    f"db://{quote(self.source_id)}/{quote(table_name)}"
                                    f"?key={quote(row_ref)}"
                                ),
                                title=table_name,
                            ),
                            score=float(sum(
                                1 for term in terms
                                if any(
                                    term.casefold() in str(row[column.name]).casefold()
                                    for column in text_columns
                                    if row[column.name] is not None
                                )
                            )),
                            metadata={"table": table_name, "key": primary_key},
                        ))
                        if len(hits) >= limit:
                            return tuple(hits)
        return tuple(sorted(hits, key=lambda hit: hit.score, reverse=True)[:limit])

    async def aclose(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
        self._metadata.clear()
        self._initialized = False


class DataLinkMCPSource:
    """Use the existing MCP connection manager for a read-only knowledge contract."""

    kind = "datalink"

    def __init__(
        self,
        config: KnowledgeSourceConfig,
        manager: MCPManager,
    ) -> None:
        if config.kind != "datalink":
            raise TypeError("DataLinkMCPSource requires a datalink source")
        self.source_id = config.id
        self.source_name = config.name
        self._server_id = str(config.settings["mcp_server_id"])
        self._collection = config.settings.get("collection")
        self._manager = manager

    async def healthcheck(self) -> None:
        status = next(
            (
                item for item in self._manager.statuses
                if item.get("id") == self._server_id
            ),
            None,
        )
        if status is None:
            raise KnowledgeSourceError(
                f"DataLink MCP server {self._server_id!r} is not configured"
            )
        if status.get("status") != "connected":
            raise KnowledgeSourceError(
                f"DataLink MCP server {self._server_id!r} is "
                f"{status.get('status', 'unavailable')}"
            )

    async def search(
        self,
        query: str,
        *,
        limit: int,
        filters: Mapping[str, object] | None = None,
    ) -> Sequence[KnowledgeHit]:
        arguments: dict[str, Any] = {"query": query, "limit": limit}
        if self._collection is not None:
            arguments["collection"] = self._collection
        if filters:
            arguments["filters"] = dict(filters)
        response = await self._call("knowledge_search", arguments)
        data = _structured_payload(response)
        results = data.get("hits", data.get("results"))
        if not isinstance(results, list):
            raise KnowledgeSourceError(
                "DataLink search response must contain a hits or results array"
            )
        hits = []
        for item in results[:limit]:
            if not isinstance(item, Mapping):
                raise KnowledgeSourceError("DataLink returned a malformed search result")
            text_value = item.get("content", item.get("text", item.get("snippet")))
            identifier = item.get("id")
            if not isinstance(text_value, str) or not text_value.strip():
                if not isinstance(identifier, str) or not identifier.strip():
                    raise KnowledgeSourceError(
                        "DataLink result must contain text or a fetchable id"
                    )
                fetched = await self._call("knowledge_fetch", {"id": identifier})
                fetched_data = _structured_payload(fetched)
                text_value = fetched_data.get("content", fetched_data.get("text"))
                if not isinstance(text_value, str) or not text_value.strip():
                    raise KnowledgeSourceError(
                        "DataLink fetch response must contain non-empty content"
                    )
                item = {**item, **fetched_data}
            uri = item.get("source_uri", item.get("uri"))
            title = item.get("title", item.get("name"))
            if not isinstance(uri, str) or not uri.strip():
                raise KnowledgeSourceError("DataLink result is missing its source URI")
            if not isinstance(title, str) or not title.strip():
                title = uri
            score = item.get("score", 0.0)
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                raise KnowledgeSourceError("DataLink result score must be numeric")
            hits.append(KnowledgeHit(
                text=text_value,
                citation=KnowledgeCitation(
                    source_id=self.source_id,
                    source_name=self.source_name,
                    uri=uri,
                    title=title,
                    location=(
                        str(item["location"])
                        if item.get("location") is not None
                        else None
                    ),
                ),
                score=float(score),
                metadata={"remote_id": identifier} if identifier else None,
            ))
        return tuple(hits)

    async def _call(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
    ) -> ToolOutput:
        try:
            result = await self._manager.call_tool(
                self._server_id,
                tool_name,
                arguments,
            )
        except Exception as exc:
            raise KnowledgeSourceError(
                f"DataLink MCP call {tool_name!r} failed: {type(exc).__name__}: {exc}"
            ) from exc
        if result.is_error:
            raise KnowledgeSourceError(
                f"DataLink MCP call {tool_name!r} returned an error"
            )
        return result

    async def aclose(self) -> None:
        return None


def _structured_payload(result: ToolOutput) -> Mapping[str, Any]:
    if isinstance(result.structured_content, Mapping):
        return result.structured_content
    try:
        payload = json.loads(result.text)
    except json.JSONDecodeError as exc:
        raise KnowledgeSourceError(
            "DataLink MCP response must be structured JSON"
        ) from exc
    if not isinstance(payload, Mapping):
        raise KnowledgeSourceError("DataLink MCP response must be a JSON object")
    return payload


async def _set_transaction_read_only(connection) -> None:
    dialect = connection.dialect.name
    if dialect not in {"postgresql", "opengauss"}:
        raise KnowledgeSourceError(
            "live database knowledge sources currently require PostgreSQL or openGauss "
            "with a read-only account"
        )
    await connection.execute(text("SET TRANSACTION READ ONLY"))


__all__ = [
    "DataLinkMCPSource",
    "DatabaseKnowledgeSource",
    "KnowledgeSourceError",
]
