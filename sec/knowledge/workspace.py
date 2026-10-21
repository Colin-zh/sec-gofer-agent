"""Workspace-scoped knowledge source definitions and retrieval policy."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from sec.knowledge.types import KnowledgeSourceKind

_SOURCE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_SECRET_KEY_PARTS = ("password", "token", "secret", "api_key", "authorization")


def _validate_no_literal_secrets(value: Any, path: str = "settings") -> None:
    if not isinstance(value, Mapping):
        return
    for key, item in value.items():
        key_text = str(key).casefold()
        if any(part in key_text for part in _SECRET_KEY_PARTS):
            raise ValueError(
                f"{path}.{key} must reference an environment variable, not store a secret"
            )
        _validate_no_literal_secrets(item, f"{path}.{key}")


@dataclass(frozen=True)
class KnowledgeSourceConfig:
    id: str
    name: str
    kind: KnowledgeSourceKind
    enabled: bool = True
    settings: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not _SOURCE_ID_RE.fullmatch(self.id):
            raise ValueError("knowledge source id must be a short alphanumeric identifier")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("knowledge source name must not be empty")
        if self.kind not in ("database", "file_kb", "datalink"):
            raise ValueError("unsupported knowledge source kind")
        if not isinstance(self.enabled, bool):
            raise TypeError("knowledge source enabled must be a boolean")
        if not isinstance(self.settings, Mapping):
            raise TypeError("knowledge source settings must be an object")
        _validate_no_literal_secrets(self.settings)
        _validate_source_settings(self.kind, self.settings)


@dataclass(frozen=True)
class WorkspaceKnowledgeConfig:
    enabled: bool = False
    sources: tuple[KnowledgeSourceConfig, ...] = ()
    top_k: int = 5
    token_budget: int = 4096
    sync_interval_minutes: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise TypeError("workspace knowledge enabled must be a boolean")
        if type(self.top_k) is not int or not 1 <= self.top_k <= 100:
            raise ValueError("knowledge top_k must be between 1 and 100")
        if type(self.token_budget) is not int or not 128 <= self.token_budget <= 100_000:
            raise ValueError("knowledge token budget must be between 128 and 100000")
        if self.sync_interval_minutes is not None and (
            type(self.sync_interval_minutes) is not int
            or not 1 <= self.sync_interval_minutes <= 43_200
        ):
            raise ValueError("knowledge sync interval must be between 1 and 43200 minutes")
        ids = [source.id for source in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("knowledge source IDs must be unique")

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> WorkspaceKnowledgeConfig:
        if not isinstance(data, Mapping):
            raise ValueError("workspace knowledge configuration must be an object")
        sources_data = data.get("sources", [])
        if not isinstance(sources_data, list):
            raise ValueError("knowledge sources must be an array")
        sources = []
        for item in sources_data:
            if not isinstance(item, Mapping):
                raise ValueError("each knowledge source must be an object")
            sources.append(KnowledgeSourceConfig(
                id=item.get("id", ""),
                name=item.get("name", ""),
                kind=item.get("kind", ""),
                enabled=item.get("enabled", True),
                settings=item.get("settings", {}),
            ))
        return cls(
            enabled=data.get("enabled", False),
            sources=tuple(sources),
            top_k=data.get("top_k", 5),
            token_budget=data.get("token_budget", 4096),
            sync_interval_minutes=data.get("sync_interval_minutes"),
        )

    def to_mapping(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "top_k": self.top_k,
            "token_budget": self.token_budget,
            "sync_interval_minutes": self.sync_interval_minutes,
            "sources": [
                {
                    "id": source.id,
                    "name": source.name,
                    "kind": source.kind,
                    "enabled": source.enabled,
                    "settings": dict(source.settings),
                }
                for source in self.sources
            ],
        }


def knowledge_config_path(workspace: Path) -> Path:
    return Path(workspace).expanduser().resolve() / ".sec" / "knowledge.json"


def load_workspace_knowledge(workspace: Path) -> WorkspaceKnowledgeConfig:
    path = knowledge_config_path(workspace)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return WorkspaceKnowledgeConfig()
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid {path.name} JSON") from exc
    return WorkspaceKnowledgeConfig.from_mapping(data)


def save_workspace_knowledge(
    workspace: Path,
    config: WorkspaceKnowledgeConfig,
) -> Path:
    path = knowledge_config_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(config.to_mapping(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.chmod(temporary, 0o600)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _validate_source_settings(
    kind: KnowledgeSourceKind,
    settings: Mapping[str, Any],
) -> None:
    if kind == "database":
        env_name = settings.get("url_env")
        if not isinstance(env_name, str) or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", env_name
        ):
            raise ValueError("database sources require a url_env environment variable name")
        tables = settings.get("tables", [])
        if not isinstance(tables, list) or not tables or any(
            not isinstance(table, str) or not table.strip() for table in tables
        ):
            raise ValueError("database sources require an explicit table allowlist")
    elif kind == "file_kb":
        document_ids = settings.get("document_ids", [])
        if not isinstance(document_ids, list) or any(
            not isinstance(document_id, str) or not document_id.strip()
            for document_id in document_ids
        ):
            raise ValueError("file knowledge document_ids must be an array of strings")
    else:
        server_id = settings.get("mcp_server_id")
        if not isinstance(server_id, str) or not _SOURCE_ID_RE.fullmatch(server_id):
            raise ValueError("DataLink sources require a valid mcp_server_id")


__all__ = [
    "KnowledgeSourceConfig",
    "WorkspaceKnowledgeConfig",
    "knowledge_config_path",
    "load_workspace_knowledge",
    "save_workspace_knowledge",
]
