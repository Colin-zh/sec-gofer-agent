"""Authored resource inspection and validated, revision-checked desktop writes.

MCP editors intentionally expose only enabled/timeout. Transport commands,
arguments, URLs, environment and headers may contain credentials and are kept
entirely outside desktop display data, then preserved on save.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from uuid import uuid4

from sec.agent.card import AgentCard
from sec.integrations.mcp import parse_configuration
from sec.resources.agents import _load_card
from sec.resources.markdown import (
    MAX_RESOURCE_BYTES, CliResource, _frontmatter, _load_resource,
)


def revision_of(source: bytes) -> str:
    return sha256(source).hexdigest()


def _read(path: Path) -> bytes:
    if path.is_symlink() or path.resolve(strict=True) != path.absolute():
        raise ValueError("Resource path changed or contains a symlink; reload first")
    with path.open("rb") as stream:
        source = stream.read(MAX_RESOURCE_BYTES + 1)
    if len(source) > MAX_RESOURCE_BYTES:
        raise ValueError("Resource is too large for desktop editing")
    source.decode("utf-8")
    return source


@dataclass(frozen=True)
class ResourceDocument:
    details: dict[str, object]
    editable_content: str | None = None
    edit_revision: str | None = None


def markdown_document(item: CliResource) -> ResourceDocument:
    source = _read(item.path)
    if _load_resource(item.path, item.path.parent, item.kind) != item:
        raise ValueError("Authored source changed since catalog load; reload first")
    frontmatter, _ = _frontmatter(source.decode("utf-8"))
    return ResourceDocument(
        {
            "kind": item.kind, "name": item.name, "description": item.description,
            "path": str(item.path), "activation": item.activation,
            "when_to_use": item.when_to_use, "match": list(item.match),
            "digest": item.digest, "frontmatter": frontmatter, "body": item.content,
            "format": "markdown",
        },
        source.decode("utf-8"), revision_of(source),
    )


def agent_document(card: AgentCard) -> ResourceDocument:
    details = asdict(card)
    details["path"] = str(card.path) if card.path is not None else None
    details.update(
        capabilities=asdict(card.capabilities), limits=asdict(card.limits),
        delegation=asdict(card.delegation), format="toml",
    )
    if card.path is None:
        details["read_only_reason"] = "Runtime-provided agent has no authored card"
        return ResourceDocument(details)
    source = _read(card.path)
    if _load_card(card.path, card.path.parent.parent) != card:
        raise ValueError("Authored card changed since catalog load; reload first")
    import tomllib

    authored = tomllib.loads(source.decode("utf-8"))
    details["authored"] = authored
    if "instructions_file" in authored:
        details["instructions_file"] = authored["instructions_file"]
        details["instructions_file_note"] = (
            "Referenced instructions are displayed read-only; edit the card or use inline instructions."
        )
    return ResourceDocument(details, source.decode("utf-8"), revision_of(source))


def _mcp_data(source: bytes) -> tuple[dict, str, dict]:
    data = json.loads(source)
    if not isinstance(data, dict) or ("servers" in data and "mcpServers" in data):
        raise ValueError("Invalid MCP configuration container")
    key = "mcpServers" if "mcpServers" in data else "servers"
    servers = data.get(key)
    if not isinstance(servers, dict):
        raise ValueError("Invalid MCP servers")
    return data, key, servers


def mcp_document(path: Path, name: str) -> ResourceDocument:
    source = _read(path)
    _, _, servers = _mcp_data(source)
    settings = servers.get(name)
    if not isinstance(settings, dict):
        raise ValueError("Unknown MCP server")
    editable = {
        "enabled": settings.get("enabled", False),
        "timeout": settings.get("timeout", 30.0),
    }
    return ResourceDocument(
        {
            "path": str(path), "format": "json", **editable,
            "transport": settings.get(
                "transport", "stdio" if "command" in settings else "streamable_http",
            ) if settings.get("transport") in (
                None, "stdio", "http", "streamable-http", "streamable_http",
            ) else "unknown",
            "editable_fields": ["enabled", "timeout"],
            "protected_fields": [
                key for key in ("transport", "command", "args", "url", "env", "headers")
                if key in settings
            ],
            "has_other_protected_fields": bool(
                set(settings) - {"enabled", "timeout", "transport", "command", "args", "url", "env", "headers"}
            ),
            "read_only_reason": (
                "Only enabled and timeout are editable. Other configuration values "
                "are withheld to protect credentials and preserved unchanged."
            ),
        },
        json.dumps(editable, ensure_ascii=False, indent=2) + "\n",
        revision_of(source),
    )


def _atomic_replace(path: Path, source: bytes, expected: str) -> None:
    """Keep original permissions, use exclusive sibling staging, and recheck CAS."""
    staging = path.with_name(f".{path.name}.{uuid4().hex}.edit")
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
        with staging.open("xb") as stream:
            os.chmod(staging, mode)
            stream.write(source)
            stream.flush()
            os.fsync(stream.fileno())
        if revision_of(_read(path)) != expected:
            raise ValueError("Resource changed since it was opened; reload before saving")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


@dataclass(frozen=True)
class SavedResource:
    path: Path
    previous: bytes
    current: bytes

    def rollback(self) -> None:
        _atomic_replace(self.path, self.previous, revision_of(self.current))


def save_document(
    kind: str, name: str, path: Path, content: str, revision: str,
) -> SavedResource:
    """Validate with production loaders before replacing an existing authored file."""
    if kind not in {"agent", "prompt", "skill", "mcp"}:
        raise ValueError(f"Editing {kind!r} resources is not supported")
    previous = _read(path)
    if not revision or revision_of(previous) != revision:
        raise ValueError("Resource changed since it was opened; reload before saving")
    current = content.encode("utf-8")
    if len(current) > MAX_RESOURCE_BYTES:
        raise ValueError("Resource is too large for desktop editing")
    if kind == "mcp":
        data, key, servers = _mcp_data(previous)
        updates = json.loads(content)
        if not isinstance(updates, dict) or set(updates) != {"enabled", "timeout"}:
            raise ValueError("Only MCP enabled and timeout can be edited")
        original = servers.get(name)
        if not isinstance(original, dict):
            raise ValueError("Unknown MCP server")
        merged = {**original, **updates}
        # Validate disabled servers too; no process or transport is started here.
        parse_configuration({key: {name: {**merged, "enabled": True}}})
        if not isinstance(updates["enabled"], bool):
            raise ValueError("MCP enabled must be boolean")
        servers[name] = merged
        current = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    else:
        staging = path.with_name(f".{path.name}.{uuid4().hex}.edit")
        try:
            validation = content
            if kind in {"prompt", "skill"}:
                metadata, _ = _frontmatter(content)
                if "name" not in metadata:
                    fallback = path.parent.name if path.name == "SKILL.md" else path.stem
                    validation = (
                        "---\nname: " + fallback + "\n" + content.split("\n", 1)[1]
                        if content.splitlines() and content.splitlines()[0].strip() == "---"
                        else f"---\nname: {fallback}\n---\n{content}"
                    )
            with staging.open("x", encoding="utf-8") as stream:
                os.chmod(staging, 0o600)
                stream.write(validation)
            loaded = (
                _load_card(staging, path.parent.parent)
                if kind == "agent" else _load_resource(staging, path.parent, kind)
            )
            identifier = loaded.id if kind == "agent" else loaded.name
            if identifier != name:
                raise ValueError("Renaming resources is not supported")
        finally:
            staging.unlink(missing_ok=True)
    _atomic_replace(path, current, revision)
    return SavedResource(path, previous, current)
