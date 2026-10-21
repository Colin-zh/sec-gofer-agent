"""Shared contracts for knowledge sources and their retrieved evidence."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

KnowledgeSourceKind = Literal["database", "file_kb", "datalink"]
KnowledgeQueryStatus = Literal["ok", "empty", "failed"]


@dataclass(frozen=True)
class KnowledgeCitation:
    """A stable, user-presentable reference to the origin of a knowledge hit."""

    source_id: str
    source_name: str
    uri: str
    title: str
    location: str | None = None

    def __post_init__(self) -> None:
        for field_name, value in (
            ("source_id", self.source_id),
            ("source_name", self.source_name),
            ("uri", self.uri),
            ("title", self.title),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"citation {field_name} must not be empty")


@dataclass(frozen=True)
class KnowledgeHit:
    """One bounded text result returned by a knowledge source."""

    text: str
    citation: KnowledgeCitation
    score: float = 0.0
    metadata: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("knowledge hit text must not be empty")
        if isinstance(self.score, bool) or not isinstance(self.score, (int, float)):
            raise TypeError("knowledge hit score must be numeric")


@dataclass(frozen=True)
class KnowledgeQueryResult:
    """Distinguish no matches from partial or complete source failures."""

    status: KnowledgeQueryStatus
    hits: tuple[KnowledgeHit, ...] = ()
    errors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in ("ok", "empty", "failed"):
            raise ValueError("unsupported knowledge query status")
        if self.status == "ok" and not self.hits:
            raise ValueError("ok knowledge result must contain hits")
        if self.status == "empty" and (self.hits or self.errors):
            raise ValueError("empty knowledge result cannot contain hits or errors")
        if self.status == "failed" and not self.errors:
            raise ValueError("failed knowledge result must contain an error")


class KnowledgeSource(Protocol):
    """Common query and lifecycle contract implemented by source adapters."""

    source_id: str
    source_name: str
    kind: KnowledgeSourceKind

    async def search(
        self,
        query: str,
        *,
        limit: int,
        filters: Mapping[str, object] | None = None,
    ) -> Sequence[KnowledgeHit]:
        """Return bounded, cited results without changing the source."""

    async def healthcheck(self) -> None:
        """Raise an explicit error when the source is unavailable or misconfigured."""

    async def aclose(self) -> None:
        """Release resources owned by this adapter."""


__all__ = [
    "KnowledgeCitation",
    "KnowledgeHit",
    "KnowledgeQueryResult",
    "KnowledgeSource",
    "KnowledgeSourceKind",
    "KnowledgeQueryStatus",
]
