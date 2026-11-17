"""会话存储（树型）。

抽象协议 + 门面委托 + SQL/内存两种实现 + 工厂。
会话树：节点带 parent_id，active_leaf 指向当前分支叶子。
乐观锁（expected_version）保证多实例并发写一致。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol, cast

from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from sec.exceptions.errors import StorageError, VersionConflictError
from sec.messages.message import (
    AnyMessage,
    AssistantMessage,
    message_from_dict,
    message_to_dict,
)
from sec.messages.usage import SessionTotals
from sec.storage.engine import Database
from sec.storage.models import MessageRow, SessionRow
from sec.utils.id import new_id
from sec.utils.text import clip_preview, display_name

if TYPE_CHECKING:  # 运行时延迟 import（见 _pending_from_json），避免 storage ↔ session 环
    from sec.session.state import PendingApproval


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
    pending_approval: tuple[PendingApproval, ...] = ()
    totals: SessionTotals = field(default_factory=SessionTotals)
    user_id: str = "local"
    name: str = ""
    # ── 会话级配置（每轮 run 生效）──
    agent_id: str = ""
    memory_enabled: bool = True
    knowledge_corpora: tuple[str, ...] = ()
    #: 子 run 归属（`as_tool` 委派的子会话 → 父会话 id；普通会话为 None）。
    parent_session_id: str | None = None


@dataclass(frozen=True, slots=True)
class SessionSummary:
    """会话列表项（**不含消息正文**——列表页不需要每条消息）。"""

    id: str
    user_id: str
    name: str
    status: str
    created_at: float
    updated_at: float
    message_count: int
    tokens_input: int
    tokens_output: int
    cost: float
    preview: str = ""
    """首条用户消息的摘要（前 `PREVIEW_CHARS` 字）。

    `name` 为空时用它代替——UUIDv7 前 8 位全是同一个时间戳前缀，
    拿来做展示名等于没有名字。
    """

    @property
    def display_name(self) -> str:
        """UI 展示名（回落规则在 `sec.session.transcript.display_name`）。"""
        return display_name(self.name, self.preview)


_SESSION_NAME_LIMIT = 200


def _normalize_name(name: str) -> str:
    """折叠空白 + 限长；空白视为「清除名称」。"""
    return " ".join(name.split())[:_SESSION_NAME_LIMIT]


def _compute_totals(entries: Any) -> SessionTotals:
    """从消息条目现算累计用量（内存后端用；只汇总已报告字段）。"""
    acc = {
        "input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_usd": 0.0,
    }
    for entry in entries:
        usage = getattr(entry.message, "usage", None)
        if usage is None:
            continue
        acc["input_tokens"] += usage.input_tokens or 0
        acc["output_tokens"] += usage.output_tokens or 0
        acc["reasoning_tokens"] += usage.reasoning_tokens or 0
        acc["cache_read_tokens"] += usage.cache_read_tokens or 0
        acc["cache_write_tokens"] += usage.cache_write_tokens or 0
        acc["cost_usd"] += usage.cost_usd or 0.0
    return SessionTotals(**acc)


def _totals_from_row(row: Any) -> SessionTotals:
    """SessionRow → 累计用量（row 为 None 时返回空）。"""
    if row is None:
        return SessionTotals()
    return SessionTotals(
        input_tokens=row.tokens_input or 0,
        output_tokens=row.tokens_output or 0,
        reasoning_tokens=row.tokens_reasoning or 0,
        cache_read_tokens=row.tokens_cache_read or 0,
        cache_write_tokens=row.tokens_cache_write or 0,
        cost_usd=row.cost or 0.0,
    )


def _pending_to_json(pending: tuple[PendingApproval, ...]) -> str:
    """待审批队列 → JSON（落盘）。

    **所有字段都要写**：`sub_session_id` / `sub_tool_use_id` / `sub_agent` 是
    `as_tool` 子 run 的审批路由信息，`agent` 是交接后的当前执行者。
    早期只写 4 个字段 → 落库再读回来这些全丢（内存 store 不走 JSON，所以
    测试没暴露），实际表现为「子 run 审批拿不到路由 / 审批报 tool not found」。
    """
    return json.dumps(
        [
            {
                "tool_use_id": p.tool_use_id,
                "name": p.name,
                "arguments": p.arguments,
                "suggestion": p.suggestion,
                "sub_session_id": p.sub_session_id,
                "sub_tool_use_id": p.sub_tool_use_id,
                "sub_agent": p.sub_agent,
                "agent": p.agent,
            }
            for p in pending
        ],
        ensure_ascii=False,
    )


def _pending_from_json(raw: str) -> tuple[Any, ...]:
    """JSON → 待审批队列（恢复）。"""
    from sec.session.state import PendingApproval  # 延迟 import（避免 storage↔session 环）

    data = json.loads(raw or "[]")
    return tuple(
        PendingApproval(
            tool_use_id=item["tool_use_id"],
            name=item["name"],
            arguments=item["arguments"],
            suggestion=item.get("suggestion"),
            sub_session_id=item.get("sub_session_id"),
            sub_tool_use_id=item.get("sub_tool_use_id"),
            sub_agent=item.get("sub_agent"),
            agent=item.get("agent") or "",
        )
        for item in data
    )


class SessionStoreProtocol(Protocol):
    """会话存储抽象协议。"""

    @property
    def database(self) -> Database | None: ...

    async def create_session(
        self,
        session_id: str,
        status: str = "idle",
        *,
        user_id: str = "local",
        name: str = "",
        parent_session_id: str | None = None,
    ) -> None: ...
    async def load(
        self, session_id: str, *, user_id: str | None = None
    ) -> SessionSnapshot | None: ...
    async def load_totals(
        self, session_id: str, *, user_id: str | None = None
    ) -> SessionTotals: ...
    async def append(
        self,
        session_id: str,
        expected_version: int,
        entries: tuple[SessionEntry, ...],
        active_leaf_id: str | None,
    ) -> int: ...
    async def delete(self, session_id: str, expected_version: int) -> None: ...
    async def list_sessions(
        self,
        *,
        user_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
        include_subruns: bool = False,
    ) -> tuple[SessionSummary, ...]: ...
    async def rename(self, session_id: str, name: str, *, user_id: str | None = None) -> None: ...
    async def list_users(self) -> tuple[str, ...]:
        """出现过的 `user_id`（去重、按最近活跃倒序）。

        管理界面的「切换用户」靠它 —— **不新建 users 表**：身份由反代/登录层
        决定，SDK 只知道「哪些 id 建过会话」。凭空造一张 users 表会让两边不一致。
        """
        ...

    async def update_settings(
        self,
        session_id: str,
        *,
        agent_id: str | None = None,
        memory_enabled: bool | None = None,
        knowledge_corpora: tuple[str, ...] | None = None,
        user_id: str | None = None,
    ) -> None: ...
    async def fork(
        self,
        session_id: str,
        *,
        from_entry_id: str | None = None,
        new_session_id: str | None = None,
        user_id: str | None = None,
        name: str = "",
    ) -> str: ...
    async def update_status(self, session_id: str, status: str) -> None: ...
    async def set_pending_approval(
        self, session_id: str, pending: tuple[PendingApproval, ...]
    ) -> None: ...
    async def update_active_leaf(
        self, session_id: str, expected_version: int, active_leaf_id: str
    ) -> int: ...
    async def update_metadata(
        self,
        session_id: str,
        expected_version: int,
        entry_id: str,
        metadata: dict[str, Any],
        *,
        transaction: AsyncSession | None = None,
        expected_metadata: dict[str, Any] | None = None,
    ) -> int: ...


def _preview_of(raw: str | None) -> str:
    """从一条消息的 **JSON** 里抽纯文本（SQL 后端用：不反序列化整个消息）。

    消息是 `{"role": ..., "content": [{"type": "text", "text": ...}]}` 的形状。
    解析失败就当空（历史数据 / 手改过的行不该让列表页崩）。

    内存后端走 `_preview_of_entries`（已有 Python 对象，不必过一遍 JSON）。
    """
    if not raw:
        return ""
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return ""
    parts = payload.get("content")
    if isinstance(parts, str):
        text = parts
    elif isinstance(parts, list):
        text = " ".join(
            str(part.get("text", ""))
            for part in parts
            if isinstance(part, dict) and part.get("type") == "text"
        )
    else:
        return ""
    return clip_preview(text)


def _preview_of_entries(entries: dict[str, Any]) -> str:
    """内存后端：按 `timestamp` 找首条 `user` 消息，抽纯文本。"""
    for entry in sorted(entries.values(), key=lambda e: e.message.timestamp):
        message = entry.message
        if getattr(message, "role", "") != "user":
            continue
        parts = message.content
        # `Message.content` 是 **tuple**（frozen dataclass），不是 list —— 别写死 list。
        if not isinstance(parts, (list, tuple)):
            continue
        text = " ".join(
            str(getattr(part, "text", "")) for part in parts if getattr(part, "type", "") == "text"
        )
        if text.strip():
            return clip_preview(text)
    return ""


def _database_for(url: str) -> Database:
    """按 URL 新建 `Database`。

    **不做全局缓存**：`Database` 持有 async engine，而 `run_sync()` 每次新建
    事件循环 —— 缓存会让同一个 engine 被多个 loop 复用，表现为请求挂起。
    长跑服务请自己持有一个 `SessionStore` 传进 `run(store=...)`。
    """
    return Database(url)


def _require_database_url() -> str:
    """取 `SEC_DATABASE_URL`，缺失则报错。

    延迟 import `Settings`：storage 是底层包，不在模块顶层依赖 config。
    """
    from sec.config.settings import Settings

    url = Settings.from_env().database_url
    if not url:
        raise ValueError(
            "database backend requires a Database: pass "
            "SessionStore('database', Database(url)) or set SEC_DATABASE_URL"
        )
    return url


def _database_from_env() -> Database:
    """按 `SEC_DATABASE_URL` 建（或复用）Database。"""
    return _database_for(_require_database_url())


def _resolve_backend() -> str:
    """未显式指定 backend 时的默认规则。

    ① `SEC_STORAGE_BACKEND` 显式配置 → 用它
    ② 未配置但 `SEC_DATABASE_URL` 有值 → `database`
    ③ 都没有 → `in_memory`

    规则②是重点：只配了数据库地址就说明你要落库，不该因为少配一个开关
    而静默退化成内存（生产上表现为「重启后历史全没”，且不报错）。
    """
    from sec.config.settings import Settings

    settings = Settings.from_env()
    if settings.storage_backend is not None:
        return settings.storage_backend
    return "database" if settings.database_url else "in_memory"


class SessionStore:
    """门面：统一入口，按 backend 委托给具体实现。

    三种建法：

        SessionStore()                        # 读配置（推荐）
        SessionStore("database", Database())  # 显式后端 + 数据库
        SessionStore.from_settings(settings)  # 显式 settings（测试/多环境）

    不传 backend 时走 `_resolve_backend()`：显式配置 > 有 DATABASE_URL > 内存。
    `backend="database"` 不传 `database` 时读 `SEC_DATABASE_URL`。

    `ensure_schema=True`（默认）：database 后端在**首次写入**时自动建缺失的表。
    生产上用迁移工具管 schema 时传 `ensure_schema=False` 关掉。
    """

    def __init__(
        self,
        backend: str | None = None,
        database: Database | None = None,
        *,
        ensure_schema: bool = True,
    ) -> None:
        if backend is None:
            backend = _resolve_backend()
        if backend == "in_memory":
            self._store: SessionStoreProtocol = InMemorySessionStore()
        elif backend == "database":
            # 优先级：显式传入 > 环境配置（SEC_DATABASE_URL）> 报错
            if database is None:
                database = _database_from_env()
            self._store = DatabaseSessionStore(database, ensure_schema=ensure_schema)
        else:
            raise ValueError(f"unsupported backend: {backend!r}")
        #: 实际生效的后端（`in_memory` / `database`）。
        #: 调用方用它判断「数据会不会在重启后消失」—— 不设这个属性的话，
        #: 只能去 `isinstance(store._store, ...)` 猜实现。
        self.backend = backend

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        backend: str | None = None,
        database: Database | None = None,
        *,
        ensure_schema: bool = True,
    ) -> SessionStore:
        """用给定 `settings`（而不是重新读环境）建 store。

        测试 / 多环境切换时用：避免 `Settings.from_env()` 去读进程环境。
        """
        kind = backend or getattr(settings, "storage_backend", None)
        if kind is None:
            kind = "database" if getattr(settings, "database_url", None) else "in_memory"
        if kind == "database" and database is None:
            url = getattr(settings, "database_url", None)
            if not url:
                raise ValueError(
                    "storage_backend='database' requires SEC_DATABASE_URL "
                    "(or pass backend/database explicitly)"
                )
            database = _database_for(url)
        return cls(kind, database, ensure_schema=ensure_schema)

    @property
    def database(self) -> Database | None:
        return self._store.database

    async def list_sessions(
        self,
        *,
        user_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
        include_subruns: bool = False,
    ) -> tuple[SessionSummary, ...]:
        return await self._store.list_sessions(
            user_id=user_id,
            status=status,
            limit=limit,
            offset=offset,
            include_subruns=include_subruns,
        )

    async def rename(self, session_id: str, name: str, *, user_id: str | None = None) -> None:
        return await self._store.rename(session_id, name, user_id=user_id)

    async def list_users(self) -> tuple[str, ...]:
        return await self._store.list_users()

    async def update_settings(
        self,
        session_id: str,
        *,
        agent_id: str | None = None,
        memory_enabled: bool | None = None,
        knowledge_corpora: tuple[str, ...] | None = None,
        user_id: str | None = None,
    ) -> None:
        return await self._store.update_settings(
            session_id,
            agent_id=agent_id,
            memory_enabled=memory_enabled,
            knowledge_corpora=knowledge_corpora,
            user_id=user_id,
        )

    async def fork(
        self,
        session_id: str,
        *,
        from_entry_id: str | None = None,
        new_session_id: str | None = None,
        user_id: str | None = None,
        name: str = "",
    ) -> str:
        return await self._store.fork(
            session_id,
            from_entry_id=from_entry_id,
            new_session_id=new_session_id,
            user_id=user_id,
            name=name,
        )

    async def create_session(
        self,
        session_id: str,
        status: str = "idle",
        *,
        user_id: str = "local",
        name: str = "",
        parent_session_id: str | None = None,
    ) -> None:
        return await self._store.create_session(
            session_id, status, user_id=user_id, name=name, parent_session_id=parent_session_id
        )

    async def load(self, session_id: str, *, user_id: str | None = None) -> SessionSnapshot | None:
        return await self._store.load(session_id, user_id=user_id)

    async def load_totals(self, session_id: str, *, user_id: str | None = None) -> SessionTotals:
        return await self._store.load_totals(session_id, user_id=user_id)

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

    async def set_pending_approval(
        self, session_id: str, pending: tuple[PendingApproval, ...]
    ) -> None:
        return await self._store.set_pending_approval(session_id, pending)

    async def update_active_leaf(
        self, session_id: str, expected_version: int, active_leaf_id: str
    ) -> int:
        return await self._store.update_active_leaf(session_id, expected_version, active_leaf_id)

    async def update_metadata(
        self,
        session_id: str,
        expected_version: int,
        entry_id: str,
        metadata: dict[str, Any],
        *,
        transaction: AsyncSession | None = None,
        expected_metadata: dict[str, Any] | None = None,
    ) -> int:
        return await self._store.update_metadata(
            session_id,
            expected_version,
            entry_id,
            metadata,
            transaction=transaction,
            expected_metadata=expected_metadata,
        )


class DatabaseSessionStore:
    """SQLAlchemy 实现（生产，落盘，多实例共享）。

    `ensure_schema=True`（默认）时惰性建表：**首次写入前**跑一次
    `create_all(checkfirst=True)`。为什么不在 `__init__` 里建——那是同步方法，
    建表是 async，只能在第一次 IO 时做。

    `load()` 特殊处理：缺表视为「没有历史」返回 `None`，不触发 DDL
    （`run()` 第一件事就是 load，不该因为查询行为去改 schema）。
    """

    def __init__(self, db: Database, *, ensure_schema: bool = True) -> None:
        self._db = db
        self._ensure_schema = ensure_schema
        self._schema_ready = False
        self._schema_lock: asyncio.Lock | None = None
        self._schema_lock_loop: asyncio.AbstractEventLoop | None = None

    @property
    def database(self) -> Database:
        return self._db

    def _lock(self) -> asyncio.Lock:
        """取与**当前**事件循环绑定的锁。

        `asyncio.Lock` 在首次 await 时绑定 loop；同一个 store 跨两次
        `run_sync()`（各自新 loop）复用时会报 "bound to a different loop"。
        加锁只在「首次建表」这一段，因此按 loop 重建的成本可以忽略。
        """
        loop = asyncio.get_running_loop()
        if self._schema_lock is None or self._schema_lock_loop is not loop:
            self._schema_lock = asyncio.Lock()
            self._schema_lock_loop = loop
        return self._schema_lock

    async def _ready(self) -> None:
        """确保 schema 就绪（幂等，并发安全）。`ensure_schema=False` 时只置标记。"""
        if self._schema_ready:
            return
        async with self._lock():
            if self._schema_ready:
                return
            if self._ensure_schema:
                await self._db.create_tables()
            self._schema_ready = True

    @asynccontextmanager
    async def _session(self) -> AsyncGenerator[AsyncSession, None]:
        """写路径统一入口：就绪检查 + 「缺表」错误翻译。"""
        await self._ready()
        try:
            async with self._db.session() as s:
                yield s
        except Exception as exc:  # noqa: BLE001 — 只翻译缺表，其余原样抛
            if not self._ensure_schema and self._is_missing_table(exc):
                await self._missing_table()
            raise

    async def _missing_table(self) -> None:
        """缺表时的错误：把底层 SQL 报错翻译成「怎么修」。"""
        raise StorageError(
            "sessions 表不存在，且 ensure_schema=False（不自动建）。\n"
            "  开发：去掉 ensure_schema=False，或先 await db.create_tables()\n"
            "  生产：先跑你的迁移（如 alembic upgrade head），再启动"
        )

    def _is_missing_table(self, exc: Exception) -> bool:
        """跨方言判定「表不存在」（SQLite / PostgreSQL）。"""
        text = str(getattr(exc, "orig", exc)).lower()
        return "no such table" in text or "does not exist" in text

    async def create_session(
        self,
        session_id: str,
        status: str = "idle",
        *,
        user_id: str = "local",
        name: str = "",
        parent_session_id: str | None = None,
    ) -> None:
        if not user_id.strip():
            raise ValueError("session user_id must be nonempty")
        await self._ready()
        async with self._session() as s:
            now = time.time()
            s.add(
                SessionRow(
                    id=session_id,
                    user_id=user_id,
                    version=0,
                    status=status,
                    name=_normalize_name(name),
                    parent_session_id=(parent_session_id or None),
                    created_at=now,
                    updated_at=now,
                )
            )
            await s.commit()

    async def update_metadata(
        self,
        session_id: str,
        expected_version: int,
        entry_id: str,
        metadata: dict[str, Any],
        *,
        transaction: AsyncSession | None = None,
        expected_metadata: dict[str, Any] | None = None,
    ) -> int:
        if transaction is not None:
            await self._ready()
            async with self._db.session() as owned:
                if transaction.get_bind() is not owned.get_bind():
                    raise ValueError("transaction belongs to a different Database")
            return await self._update_metadata(
                transaction, session_id, expected_version, entry_id, metadata, expected_metadata
            )
        async with self._session() as s:
            version = await self._update_metadata(
                s, session_id, expected_version, entry_id, metadata, expected_metadata
            )
            await s.commit()
        return version

    async def _update_metadata(
        self,
        s: AsyncSession,
        session_id: str,
        expected_version: int,
        entry_id: str,
        metadata: dict[str, Any],
        expected_metadata: dict[str, Any] | None,
    ) -> int:
        if s.get_bind().dialect.name == "sqlite":
            # sqlite 的 legacy 模式不会为 SAVEPOINT 启动外层事务；先执行无变化 DML。
            await s.execute(
                update(SessionRow)
                .where(SessionRow.id == session_id, SessionRow.version == expected_version)
                .values(version=SessionRow.version)
            )
        # 保存点保证调用方捕获校验错误后也不会误提交递增的版本。
        async with s.begin_nested():
            result = cast(
                CursorResult[Any],
                await s.execute(
                    update(SessionRow)
                    .where(
                        SessionRow.id == session_id,
                        SessionRow.version == expected_version,
                    )
                    .values(version=SessionRow.version + 1)
                ),
            )
            if result.rowcount == 0:
                raise VersionConflictError(f"version conflict for session {session_id!r}")
            row = await s.get(MessageRow, entry_id, populate_existing=True)
            if row is None or row.session_id != session_id:
                raise ValueError(f"unknown entry {entry_id!r} in session {session_id!r}")
            message = message_from_dict(json.loads(row.content))
            _check_expected_metadata(message.metadata, expected_metadata)
            updated = replace(message, metadata={**message.metadata, **metadata})
            row.content = json.dumps(message_to_dict(updated), ensure_ascii=False)
            await s.flush()
        return expected_version + 1

    async def load(self, session_id: str, *, user_id: str | None = None) -> SessionSnapshot | None:
        """按 id 加载。`user_id` 非 None 时校验归属（不匹配返回 None，不泄露「存在但无权」）。

        缺表 = 「没有历史」→ 返回 None，不触发建表也不报错。
        """
        await self._ready()
        try:
            async with self._db.session() as s:
                row = await s.get(SessionRow, session_id)
                if row is None or (user_id is not None and row.user_id != user_id):
                    return None
                result = await s.execute(
                    select(MessageRow).where(MessageRow.session_id == session_id)
                )
                rows = result.scalars().all()
        except Exception as exc:  # noqa: BLE001 — 缺表视为「没有历史」
            if self._is_missing_table(exc):
                return None
            raise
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
            pending_approval=_pending_from_json(row.pending_approval),
            totals=_totals_from_row(row),
            user_id=row.user_id,
            name=row.name or "",
            agent_id=row.agent_id or "",
            memory_enabled=bool(row.memory_enabled),
            knowledge_corpora=tuple(json.loads(row.knowledge_corpora or "[]")),
            parent_session_id=row.parent_session_id or None,
        )

    async def load_totals(self, session_id: str, *, user_id: str | None = None) -> SessionTotals:
        """缺表 = 没有任何花费统计 → 返回空 `SessionTotals`（不报错）。"""
        await self._ready()
        try:
            async with self._db.session() as s:
                row = await s.get(SessionRow, session_id)
        except Exception as exc:  # noqa: BLE001 — 缺表视为「无记录」
            if self._is_missing_table(exc):
                return SessionTotals()
            raise
        if row is None or (user_id is not None and row.user_id != user_id):
            return SessionTotals()
        return _totals_from_row(row)

    async def append(
        self,
        session_id: str,
        expected_version: int,
        entries: tuple[SessionEntry, ...],
        active_leaf_id: str | None,
    ) -> int:
        async with self._session() as s:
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
                        updated_at=time.time(),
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
                            # 只汇总 provider 已报告的字段（None 不推测为 0）
                            tokens_input=SessionRow.tokens_input + (u.input_tokens or 0),
                            tokens_output=SessionRow.tokens_output + (u.output_tokens or 0),
                            tokens_reasoning=SessionRow.tokens_reasoning
                            + (u.reasoning_tokens or 0),
                            tokens_cache_read=SessionRow.tokens_cache_read
                            + (u.cache_read_tokens or 0),
                            tokens_cache_write=SessionRow.tokens_cache_write
                            + (u.cache_write_tokens or 0),
                            cost=SessionRow.cost + (u.cost_usd or 0.0),
                        )
                    )

            await s.commit()
        return expected_version + 1

    async def delete(self, session_id: str, expected_version: int) -> None:
        async with self._session() as s:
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
        async with self._session() as s:
            await s.execute(
                update(SessionRow).where(SessionRow.id == session_id).values(status=status)
            )
            await s.commit()

    async def set_pending_approval(
        self, session_id: str, pending: tuple[PendingApproval, ...]
    ) -> None:
        async with self._session() as s:
            await s.execute(
                update(SessionRow)
                .where(SessionRow.id == session_id)
                .values(pending_approval=_pending_to_json(pending))
            )
            await s.commit()

    async def update_active_leaf(
        self, session_id: str, expected_version: int, active_leaf_id: str
    ) -> int:
        async with self._session() as s:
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
                        updated_at=time.time(),
                    )
                ),
            )
            if result.rowcount == 0:
                raise VersionConflictError(f"version conflict for session {session_id!r}")
            await s.commit()
        return expected_version + 1

    # ── 会话列表 / 重命名 / 分叉 ──────────────────────

    async def list_sessions(
        self,
        *,
        user_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
        include_subruns: bool = False,
    ) -> tuple[SessionSummary, ...]:
        """按 `updated_at` 倒序列出会话（不含消息正文）。

        `include_subruns=False`（默认）不列 `as_tool` 子 run —— 它们是委派的内部实现。
        """
        if limit < 1:
            raise ValueError("limit must be >= 1")
        await self._ready()
        # 首条 user 消息的原始 JSON：相关子查询，sqlite / postgres 都支持。
        # 多取一个 large text 列（每行几十到几百字节），换掉「一串 hex 当名字」。
        first_user = (
            select(MessageRow.content)
            .where(
                MessageRow.session_id == SessionRow.id,
                MessageRow.role == "user",
            )
            .order_by(MessageRow.timestamp)
            .limit(1)
            .correlate(SessionRow)
            .scalar_subquery()
        )
        stmt = (
            select(
                SessionRow,
                func.count(MessageRow.id).label("message_count"),
                first_user.label("preview_raw"),
            )
            .outerjoin(MessageRow, MessageRow.session_id == SessionRow.id)
            .group_by(SessionRow.id, first_user)
            .order_by(SessionRow.updated_at.desc(), SessionRow.id)
            .limit(limit)
            .offset(offset)
        )
        if user_id is not None:
            stmt = stmt.where(SessionRow.user_id == user_id)
        if status is not None:
            stmt = stmt.where(SessionRow.status == status)
        if not include_subruns:
            # 子 run（`as_tool` 委派）默认不列：它们是内部实现，不是用户的对话
            stmt = stmt.where(SessionRow.parent_session_id.is_(None))

        async with self._session() as s:
            rows = (await s.execute(stmt)).all()
        return tuple(
            SessionSummary(
                id=row.id,
                user_id=row.user_id,
                name=row.name or "",
                status=row.status,
                created_at=row.created_at,
                updated_at=row.updated_at,
                message_count=count,
                tokens_input=row.tokens_input,
                tokens_output=row.tokens_output,
                cost=row.cost,
                preview=_preview_of(raw),
            )
            for row, count, raw in rows
        )

    async def rename(self, session_id: str, name: str, *, user_id: str | None = None) -> None:
        """重命名（空白 = 清除，UI 回落到 id 前缀）。

        不用乐观锁：重命名冲突无所谓（后写赢），且它不是树写入。
        """
        await self._ready()
        async with self._session() as s:
            row = await s.get(SessionRow, session_id)
            if row is None:
                raise StorageError(f"session not found: {session_id!r}")
            if user_id is not None and row.user_id != user_id:
                raise StorageError(
                    f"session {session_id!r} belongs to another user "
                    f"(expected {user_id!r}, got {row.user_id!r})"
                )
            row.name = _normalize_name(name)
            await s.commit()

    async def list_users(self) -> tuple[str, ...]:
        """按最近活跃倒序的去重 user_id（含零会话用户不可能出现，见协议注释）。"""
        await self._ready()
        try:
            async with self._db.session() as s:
                rows = (
                    await s.execute(
                        select(SessionRow.user_id, func.max(SessionRow.updated_at))
                        .group_by(SessionRow.user_id)
                        .order_by(func.max(SessionRow.updated_at).desc())
                    )
                ).all()
        except Exception as exc:  # noqa: BLE001 — 缺表 = 还没有任何用户
            if self._is_missing_table(exc):
                return ()
            raise
        return tuple(str(row[0]) for row in rows)

    async def update_settings(
        self,
        session_id: str,
        *,
        agent_id: str | None = None,
        memory_enabled: bool | None = None,
        knowledge_corpora: tuple[str, ...] | None = None,
        user_id: str | None = None,
    ) -> None:
        """改会话级配置（agent / 记忆开关 / 记忆节奏 / 追加语料库）。

        **不做乐观锁**：和 `rename` 同理，配置冲突无所谓（后写赢），
        而且它不是树写入（不碰 `version` / `active_leaf_id`）。
        """
        await self._ready()
        async with self._session() as s:
            row = await s.get(SessionRow, session_id)
            if row is None:
                raise StorageError(f"session not found: {session_id!r}")
            if user_id is not None and row.user_id != user_id:
                raise StorageError(
                    f"session {session_id!r} belongs to another user "
                    f"(expected {user_id!r}, got {row.user_id!r})"
                )
            if agent_id is not None:
                row.agent_id = agent_id.strip()[:64]
            if memory_enabled is not None:
                row.memory_enabled = bool(memory_enabled)
            if knowledge_corpora is not None:
                # 去重 + 保序：用户可能拖进来重复的
                seen: list[str] = []
                for corpus in knowledge_corpora:
                    name = corpus.strip()
                    if name and name not in seen:
                        seen.append(name)
                row.knowledge_corpora = json.dumps(seen, ensure_ascii=False)
            row.updated_at = time.time()
            await s.commit()

    async def fork(
        self,
        session_id: str,
        *,
        from_entry_id: str | None = None,
        new_session_id: str | None = None,
        user_id: str | None = None,
        name: str = "",
    ) -> str:
        """从某条消息分叉出**新会话**（复制从根到该消息的路径）。

        **entry id 全部重新分配**：`messages.id` 是全局主键，跨会话复用会撞。
        """
        snapshot = await self.load(session_id, user_id=user_id)
        if snapshot is None:
            raise StorageError(f"session not found: {session_id!r}")
        target = from_entry_id or snapshot.active_leaf_id
        if target is None:
            raise StorageError(f"session {session_id!r} has no messages to fork from")

        by_id = {entry.id: entry for entry in snapshot.entries}
        if target not in by_id:
            raise StorageError(f"unknown entry {target!r} in session {session_id!r}")

        path: list[SessionEntry] = []
        cursor: str | None = target
        while cursor is not None:
            path.append(by_id[cursor])
            cursor = by_id[cursor].parent_id
        path.reverse()

        fork_id = new_session_id or new_id()
        await self.create_session(fork_id, "idle", user_id=snapshot.user_id, name=name)

        id_map: dict[str, str] = {}
        copied: list[SessionEntry] = []
        for entry in path:
            new_entry_id = new_id()
            id_map[entry.id] = new_entry_id
            copied.append(
                SessionEntry(
                    id=new_entry_id,
                    parent_id=id_map.get(entry.parent_id) if entry.parent_id else None,
                    message=entry.message,
                    first_kept_id=id_map.get(entry.first_kept_id) if entry.first_kept_id else None,
                )
            )
        if copied:
            await self.append(fork_id, 0, tuple(copied), copied[-1].id)
        return fork_id


class InMemorySessionStore:
    """内存实现（测试/单机，快）。"""

    def __init__(self) -> None:
        self._sessions: dict[
            str, tuple[int, str, str | None]
        ] = {}  # id -> (version, status, active_leaf)
        self._entries: dict[str, dict[str, SessionEntry]] = {}  # session_id -> {entry_id: entry}
        self._pending: dict[str, tuple[PendingApproval, ...]] = {}  # session_id -> 审批队列
        self._owners: dict[str, str] = {}  # session_id -> user_id（归属校验）
        self._names: dict[str, str] = {}  # session_id -> 用户可见名
        self._created: dict[str, float] = {}  # session_id -> 创建时间
        self._updated: dict[str, float] = {}  # session_id -> 最后写入时间
        #: 会话级配置（agent / 记忆开关 / 追加语料库）—— 和 SQL 后端的三列对应
        self._settings: dict[str, dict[str, Any]] = {}
        #: 子 run 归属（`as_tool` 委派）—— 对应 SQL 的 `parent_session_id`
        self._parent: dict[str, str | None] = {}

    @property
    def database(self) -> None:
        return None

    async def create_session(
        self,
        session_id: str,
        status: str = "idle",
        *,
        user_id: str = "local",
        name: str = "",
        parent_session_id: str | None = None,
    ) -> None:
        if not user_id.strip():
            raise ValueError("session user_id must be nonempty")
        if session_id in self._sessions:
            # 与 database 后端一致：不静默覆盖已有会话（可能是别人的）
            raise ValueError(f"session already exists: {session_id!r}")
        self._sessions[session_id] = (0, status, None)
        self._entries[session_id] = {}
        self._pending[session_id] = ()
        self._owners[session_id] = user_id
        self._names[session_id] = _normalize_name(name)
        self._parent[session_id] = parent_session_id or None
        self._created[session_id] = time.time()
        self._updated[session_id] = self._created[session_id]
        self._settings[session_id] = {
            "agent_id": "",
            "memory_enabled": True,
            "knowledge_corpora": (),
        }

    # ── 会话列表 / 重命名 / 分叉 ──────────────────────

    async def list_sessions(
        self,
        *,
        user_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
        include_subruns: bool = False,
    ) -> tuple[SessionSummary, ...]:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        items = []
        for session_id, (_version, session_status, _) in self._sessions.items():
            owner = self._owners.get(session_id, "local")
            if user_id is not None and owner != user_id:
                continue
            if status is not None and session_status != status:
                continue
            if not include_subruns and self._parent.get(session_id) is not None:
                continue
            entries = self._entries.get(session_id, {})
            items.append(
                SessionSummary(
                    id=session_id,
                    user_id=owner,
                    name=self._names.get(session_id, ""),
                    status=session_status,
                    created_at=self._created.get(session_id, 0.0),
                    # 每次写都刷新（和 SQL 后端的 `updated_at` 一致）
                    updated_at=self._updated.get(session_id, self._created.get(session_id, 0.0)),
                    message_count=len(entries),
                    tokens_input=0,
                    tokens_output=0,
                    cost=0.0,
                    preview=_preview_of_entries(entries),
                )
            )
        items.sort(key=lambda item: (-item.updated_at, item.id))
        return tuple(items[offset : offset + limit])

    async def list_users(self) -> tuple[str, ...]:
        counts: dict[str, float] = {}
        for session_id, owner in self._owners.items():
            counts[owner] = max(counts.get(owner, 0.0), self._updated.get(session_id, 0.0))
        return tuple(owner for owner, _ in sorted(counts.items(), key=lambda kv: -kv[1]))

    async def update_settings(
        self,
        session_id: str,
        *,
        agent_id: str | None = None,
        memory_enabled: bool | None = None,
        knowledge_corpora: tuple[str, ...] | None = None,
        user_id: str | None = None,
    ) -> None:
        if session_id not in self._sessions:
            raise StorageError(f"session not found: {session_id!r}")
        owner = self._owners.get(session_id, "local")
        if user_id is not None and owner != user_id:
            raise StorageError(
                f"session {session_id!r} belongs to another user "
                f"(expected {user_id!r}, got {owner!r})"
            )
        if agent_id is not None:
            self._settings[session_id]["agent_id"] = agent_id.strip()[:64]
        if memory_enabled is not None:
            self._settings[session_id]["memory_enabled"] = bool(memory_enabled)
        if knowledge_corpora is not None:
            self._settings[session_id]["knowledge_corpora"] = tuple(
                dict.fromkeys(c.strip() for c in knowledge_corpora if c.strip())
            )
        self._updated[session_id] = time.time()

    async def rename(self, session_id: str, name: str, *, user_id: str | None = None) -> None:
        if session_id not in self._sessions:
            raise StorageError(f"session not found: {session_id!r}")
        owner = self._owners.get(session_id, "local")
        if user_id is not None and owner != user_id:
            raise StorageError(
                f"session {session_id!r} belongs to another user "
                f"(expected {user_id!r}, got {owner!r})"
            )
        self._names[session_id] = _normalize_name(name)

    async def fork(
        self,
        session_id: str,
        *,
        from_entry_id: str | None = None,
        new_session_id: str | None = None,
        user_id: str | None = None,
        name: str = "",
    ) -> str:
        snapshot = await self.load(session_id, user_id=user_id)
        if snapshot is None:
            raise StorageError(f"session not found: {session_id!r}")
        target = from_entry_id or snapshot.active_leaf_id
        if target is None:
            raise StorageError(f"session {session_id!r} has no messages to fork from")

        by_id = {entry.id: entry for entry in snapshot.entries}
        if target not in by_id:
            raise StorageError(f"unknown entry {target!r} in session {session_id!r}")

        path: list[SessionEntry] = []
        cursor: str | None = target
        while cursor is not None:
            path.append(by_id[cursor])
            cursor = by_id[cursor].parent_id
        path.reverse()

        fork_id = new_session_id or new_id()
        await self.create_session(fork_id, "idle", user_id=snapshot.user_id, name=name)

        id_map: dict[str, str] = {}
        for entry in path:
            new_entry_id = new_id()
            id_map[entry.id] = new_entry_id
            self._entries[fork_id][new_entry_id] = SessionEntry(
                id=new_entry_id,
                parent_id=id_map.get(entry.parent_id) if entry.parent_id else None,
                message=entry.message,
                first_kept_id=id_map.get(entry.first_kept_id) if entry.first_kept_id else None,
            )
        if path:
            version, status_now, _ = self._sessions[fork_id]
            self._sessions[fork_id] = (version + 1, status_now, id_map[path[-1].id])
        return fork_id

    async def update_metadata(
        self,
        session_id: str,
        expected_version: int,
        entry_id: str,
        metadata: dict[str, Any],
        *,
        transaction: AsyncSession | None = None,
        expected_metadata: dict[str, Any] | None = None,
    ) -> int:
        if transaction is not None:
            raise ValueError("in-memory session store does not support SQL transactions")
        meta = self._sessions.get(session_id)
        if meta is None or meta[0] != expected_version:
            raise VersionConflictError(f"version conflict for session {session_id!r}")
        entry = self._entries[session_id].get(entry_id)
        if entry is None:
            raise ValueError(f"unknown entry {entry_id!r} in session {session_id!r}")
        _check_expected_metadata(entry.message.metadata, expected_metadata)
        message = replace(entry.message, metadata={**entry.message.metadata, **metadata})
        self._entries[session_id][entry_id] = replace(entry, message=message)
        self._sessions[session_id] = (expected_version + 1, meta[1], meta[2])
        return expected_version + 1

    async def load(self, session_id: str, *, user_id: str | None = None) -> SessionSnapshot | None:
        """按 id 加载。`user_id` 非 None 时校验归属（不匹配返回 None）。"""
        meta = self._sessions.get(session_id)
        if meta is None or (user_id is not None and self._owners.get(session_id) != user_id):
            return None
        version, status, active_leaf_id = meta
        entries = tuple(self._entries.get(session_id, {}).values())
        settings = self._settings.get(session_id, {})
        return SessionSnapshot(
            id=session_id,
            version=version,
            status=status,
            active_leaf_id=active_leaf_id,
            entries=entries,
            pending_approval=self._pending.get(session_id, ()),
            totals=_compute_totals(entries),
            user_id=user_id if user_id is not None else self._owners.get(session_id, "local"),
            name=self._names.get(session_id, ""),
            agent_id=str(settings.get("agent_id") or ""),
            memory_enabled=bool(settings.get("memory_enabled", True)),
            knowledge_corpora=tuple(settings.get("knowledge_corpora") or ()),
            parent_session_id=self._parent.get(session_id),
        )

    async def load_totals(self, session_id: str, *, user_id: str | None = None) -> SessionTotals:
        if user_id is not None and self._owners.get(session_id) != user_id:
            return SessionTotals()
        return _compute_totals(self._entries.get(session_id, {}).values())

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

    async def set_pending_approval(
        self, session_id: str, pending: tuple[PendingApproval, ...]
    ) -> None:
        if session_id in self._sessions:
            self._pending[session_id] = pending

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


def _check_expected_metadata(
    metadata: dict[str, Any], expected_metadata: dict[str, Any] | None
) -> None:
    if expected_metadata is not None and any(
        key not in metadata or metadata[key] != value for key, value in expected_metadata.items()
    ):
        raise VersionConflictError("source metadata changed")


def create_store(settings: Any, backend: str | None = None) -> SessionStore:
    """从 Settings 创建会话存储（向后兼容的别名）。

    等价于 `SessionStore.from_settings(settings, backend)`；新代码用后者更直覂。

    **每次调用都新建 `SessionStore` 实例**（不缓存），但 `Database` 本身按 URL 复用——
    所以数据库后端不会每次 run 建一个新连接池。

    `in_memory` 后端的历史仍不跨 run：要续跑请自己持有一个 `SessionStore` 传进 `run(store=...)`。
    """
    return SessionStore.from_settings(settings, backend=backend)
