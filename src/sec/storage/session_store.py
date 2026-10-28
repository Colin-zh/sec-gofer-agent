"""会话存储（树型）。

抽象协议 + 门面委托 + SQL/内存两种实现 + 工厂。
会话树：节点带 parent_id，active_leaf 指向当前分支叶子。
乐观锁（expected_version）保证多实例并发写一致。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Protocol, cast

from sqlalchemy import CursorResult, delete, select, update

from sec.exceptions.errors import VersionConflictError
from sec.messages.message import (
    AnyMessage,
    AssistantMessage,
    message_from_dict,
    message_to_dict,
)
from sec.storage.engine import Database
from sec.storage.models import MessageRow, SessionRow


@dataclass(frozen=True, slots=True)
class SessionEntry:
    """会话树节点。"""

    id: str
    parent_id: str | None
    message: AnyMessage
    first_kept_id: str | None = None  # summary 节点专用：保留起点（firstKeptEntryId）


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    """会话树快照（加载结果）。"""

    id: str
    version: int
    status: str
    active_leaf_id: str | None
    entries: tuple[SessionEntry, ...]


class SessionStoreProtocol(Protocol):
    """会话存储抽象协议。"""

    async def create_session(self, session_id: str, status: str = "idle") -> None: ...
    async def load(self, session_id: str) -> SessionSnapshot | None: ...
    async def append(
        self,
        session_id: str,
        expected_version: int,
        entries: tuple[SessionEntry, ...],
        active_leaf_id: str | None,
    ) -> int: ...
    async def delete(self, session_id: str, expected_version: int) -> None: ...
    async def update_status(self, session_id: str, status: str) -> None: ...
    async def update_active_leaf(
        self, session_id: str, expected_version: int, active_leaf_id: str
    ) -> int: ...


class SessionStore:
    """门面：统一入口，按 backend 委托给具体实现。"""

    def __init__(
        self,
        backend: str = "in_memory",
        database: Database | None = None,
    ) -> None:
        if backend == "in_memory":
            self._store: SessionStoreProtocol = InMemorySessionStore()
        elif backend == "database":
            if database is None:
                raise ValueError("database backend requires a Database")
            self._store = DatabaseSessionStore(database)
        else:
            raise ValueError(f"unsupported backend: {backend!r}")

    async def create_session(self, session_id: str, status: str = "idle") -> None:
        return await self._store.create_session(session_id, status)

    async def load(self, session_id: str) -> SessionSnapshot | None:
        return await self._store.load(session_id)

    async def append(
        self,
        session_id: str,
        expected_version: int,
        entries: tuple[SessionEntry, ...],
        active_leaf_id: str | None,
    ) -> int:
        return await self._store.append(session_id, expected_version, entries, active_leaf_id)

    async def delete(self, session_id: str, expected_version: int) -> None:
        return await self._store.delete(session_id, expected_version)

    async def update_status(self, session_id: str, status: str) -> None:
        return await self._store.update_status(session_id, status)

    async def update_active_leaf(
        self, session_id: str, expected_version: int, active_leaf_id: str
    ) -> int:
        return await self._store.update_active_leaf(session_id, expected_version, active_leaf_id)


class DatabaseSessionStore:
    """SQLAlchemy 实现（生产，落盘，多实例共享）。"""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def create_session(self, session_id: str, status: str = "idle") -> None:
        async with self._db.session() as s:
            s.add(SessionRow(id=session_id, version=0, status=status))
            await s.commit()

    async def load(self, session_id: str) -> SessionSnapshot | None:
        async with self._db.session() as s:
            row = await s.get(SessionRow, session_id)
            if row is None:
                return None
            result = await s.execute(select(MessageRow).where(MessageRow.session_id == session_id))
            rows = result.scalars().all()
        entries = tuple(
            SessionEntry(
                id=r.id,
                parent_id=r.parent_id,
                message=message_from_dict(json.loads(r.content)),
                first_kept_id=r.first_kept_id,
            )
            for r in rows
        )
        return SessionSnapshot(
            id=row.id,
            version=row.version,
            status=row.status,
            active_leaf_id=row.active_leaf_id,
            entries=entries,
        )

    async def append(
        self,
        session_id: str,
        expected_version: int,
        entries: tuple[SessionEntry, ...],
        active_leaf_id: str | None,
    ) -> int:
        async with self._db.session() as s:
            # 乐观锁：版本校验 + 自增 + 更新 active_leaf
            result = cast(
                CursorResult[Any],
                await s.execute(
                    update(SessionRow)
                    .where(
                        SessionRow.id == session_id,
                        SessionRow.version == expected_version,
                    )
                    .values(
                        version=SessionRow.version + 1,
                        active_leaf_id=active_leaf_id,
                    )
                ),
            )
            if result.rowcount == 0:
                raise VersionConflictError(
                    f"version conflict for session {session_id!r} (expected {expected_version})"
                )

            # 插入节点批次
            for entry in entries:
                s.add(
                    MessageRow(
                        id=entry.id,
                        session_id=session_id,
                        parent_id=entry.parent_id,
                        first_kept_id=entry.first_kept_id,
                        role=entry.message.role,
                        content=json.dumps(message_to_dict(entry.message), ensure_ascii=False),
                        timestamp=time.time(),
                    )
                )

            # 同步 usage 汇总（批次内 AssistantMessage）
            for entry in entries:
                if isinstance(entry.message, AssistantMessage) and entry.message.usage is not None:
                    u = entry.message.usage
                    await s.execute(
                        update(SessionRow)
                        .where(SessionRow.id == session_id)
                        .values(
                            tokens_input=SessionRow.tokens_input + u.input_tokens,
                            tokens_output=SessionRow.tokens_output + u.output_tokens,
                            tokens_reasoning=SessionRow.tokens_reasoning + u.reasoning_tokens,
                            tokens_cache_read=SessionRow.tokens_cache_read + u.cache_read_tokens,
                            tokens_cache_write=SessionRow.tokens_cache_write + u.cache_write_tokens,
                        )
                    )

            await s.commit()
        return expected_version + 1

    async def delete(self, session_id: str, expected_version: int) -> None:
        async with self._db.session() as s:
            result = cast(
                CursorResult[Any],
                await s.execute(
                    delete(SessionRow).where(
                        SessionRow.id == session_id,
                        SessionRow.version == expected_version,
                    )
                ),
            )
            if result.rowcount == 0:
                raise VersionConflictError(f"version conflict for session {session_id!r}")
            await s.execute(delete(MessageRow).where(MessageRow.session_id == session_id))
            await s.commit()

    async def update_status(self, session_id: str, status: str) -> None:
        async with self._db.session() as s:
            await s.execute(
                update(SessionRow).where(SessionRow.id == session_id).values(status=status)
            )
            await s.commit()

    async def update_active_leaf(
        self, session_id: str, expected_version: int, active_leaf_id: str
    ) -> int:
        async with self._db.session() as s:
            result = cast(
                CursorResult[Any],
                await s.execute(
                    update(SessionRow)
                    .where(
                        SessionRow.id == session_id,
                        SessionRow.version == expected_version,
                    )
                    .values(
                        version=SessionRow.version + 1,
                        active_leaf_id=active_leaf_id,
                    )
                ),
            )
            if result.rowcount == 0:
                raise VersionConflictError(f"version conflict for session {session_id!r}")
            await s.commit()
        return expected_version + 1


class InMemorySessionStore:
    """内存实现（测试/单机，快）。"""

    def __init__(self) -> None:
        self._sessions: dict[
            str, tuple[int, str, str | None]
        ] = {}  # id -> (version, status, active_leaf)
        self._entries: dict[str, dict[str, SessionEntry]] = {}  # session_id -> {entry_id: entry}

    async def create_session(self, session_id: str, status: str = "idle") -> None:
        self._sessions[session_id] = (0, status, None)
        self._entries[session_id] = {}

    async def load(self, session_id: str) -> SessionSnapshot | None:
        meta = self._sessions.get(session_id)
        if meta is None:
            return None
        version, status, active_leaf_id = meta
        return SessionSnapshot(
            id=session_id,
            version=version,
            status=status,
            active_leaf_id=active_leaf_id,
            entries=tuple(self._entries.get(session_id, {}).values()),
        )

    async def append(
        self,
        session_id: str,
        expected_version: int,
        entries: tuple[SessionEntry, ...],
        active_leaf_id: str | None,
    ) -> int:
        meta = self._sessions.get(session_id)
        if meta is None:
            raise ValueError(f"session not found: {session_id!r}")
        version, status, _ = meta
        if version != expected_version:
            raise VersionConflictError(
                f"version conflict for session {session_id!r} (expected {expected_version})"
            )
        for entry in entries:
            self._entries.setdefault(session_id, {})[entry.id] = entry
        self._sessions[session_id] = (version + 1, status, active_leaf_id)
        return version + 1

    async def delete(self, session_id: str, expected_version: int) -> None:
        meta = self._sessions.get(session_id)
        if meta is None:
            return
        version, _, _ = meta
        if version != expected_version:
            raise VersionConflictError(f"version conflict for session {session_id!r}")
        self._sessions.pop(session_id, None)
        self._entries.pop(session_id, None)

    async def update_status(self, session_id: str, status: str) -> None:
        meta = self._sessions.get(session_id)
        if meta is None:
            return
        version, _, active_leaf = meta
        self._sessions[session_id] = (version, status, active_leaf)

    async def update_active_leaf(
        self, session_id: str, expected_version: int, active_leaf_id: str
    ) -> int:
        meta = self._sessions.get(session_id)
        if meta is None:
            raise ValueError(f"session not found: {session_id!r}")
        version, status, _ = meta
        if version != expected_version:
            raise VersionConflictError(f"version conflict for session {session_id!r}")
        self._sessions[session_id] = (version + 1, status, active_leaf_id)
        return version + 1


def create_store(settings: Any, backend: str | None = None) -> SessionStore:
    """从 Settings 创建会话存储（工厂）。"""
    kind = backend or getattr(settings, "storage_backend", "in_memory")
    if kind == "database":
        url = getattr(settings, "database_url", None) or "sqlite+aiosqlite:///:memory:"
        return SessionStore("database", Database(url))
    if kind == "in_memory":
        return SessionStore("in_memory")
    raise ValueError(f"unsupported backend: {kind!r}")
