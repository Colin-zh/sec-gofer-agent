"""Read-only adapters for SQL knowledge sources."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from sqlalchemy import MetaData, String, or_, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from sec.knowledge.types import KnowledgeCitation, KnowledgeHit
from sec.knowledge.workspace import KnowledgeSourceConfig
from sec.storage.memory_store._search import keyword_terms


class KnowledgeSourceError(RuntimeError):
    """A configured knowledge source could not return usable read-only results."""


@dataclass(frozen=True)
class DatabaseColumn:
    name: str
    type_name: str
    nullable: bool
    primary_key: bool


@dataclass(frozen=True)
class DatabaseTableSchema:
    table: str
    columns: tuple[DatabaseColumn, ...]


@dataclass(frozen=True)
class TablePreview:
    table: str
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]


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

    async def list_schema(self) -> tuple[DatabaseTableSchema, ...]:
        """Describe the allowlisted tables without reading any rows."""
        await self._reflect()
        result = []
        for table_name in self._allowed_tables:
            table = self._metadata.tables[table_name]
            columns = tuple(
                DatabaseColumn(
                    name=column.name,
                    type_name=str(column.type),
                    nullable=column.nullable,
                    primary_key=column.primary_key,
                )
                for column in table.columns
            )
            result.append(DatabaseTableSchema(table=table_name, columns=columns))
        return tuple(result)

    async def preview_table(
        self,
        table_name: str,
        *,
        limit: int = 20,
    ) -> TablePreview:
        """Sample a bounded number of rows from one allowlisted table, read-only."""
        if not isinstance(table_name, str) or not table_name.strip():
            raise ValueError("table name must not be empty")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("table preview limit must be between 1 and 100")
        if table_name not in self._allowed_tables:
            raise KnowledgeSourceError(
                f"database source {self.source_id!r} cannot access table "
                f"{table_name!r}"
            )
        await self._reflect()
        engine = await self._get_engine()
        table = self._metadata.tables[table_name]
        columns = tuple(column.name for column in table.columns)
        async with engine.connect() as connection:
            async with connection.begin():
                await _set_transaction_read_only(connection)
                rows = (await connection.execute(select(table).limit(limit))).all()
        rendered = tuple(tuple(row) for row in rows)
        return TablePreview(table=table_name, columns=columns, rows=rendered)

    async def aclose(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
        self._metadata.clear()
        self._initialized = False


async def _set_transaction_read_only(connection) -> None:
    dialect = connection.dialect.name
    if dialect not in {"postgresql", "opengauss"}:
        raise KnowledgeSourceError(
            "live database knowledge sources currently require PostgreSQL or openGauss "
            "with a read-only account"
        )
    await connection.execute(text("SET TRANSACTION READ ONLY"))


__all__ = [
    "DatabaseColumn",
    "DatabaseKnowledgeSource",
    "DatabaseTableSchema",
    "KnowledgeSourceError",
    "TablePreview",
]
