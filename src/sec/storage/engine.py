"""异步数据库引擎。

负责 SQLAlchemy 异步引擎与连接池的创建、建表、会话与释放。
默认 aiosqlite，URL 换 postgresql+asyncpg 即可切 PostgreSQL。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from sec.storage.models import Base


def _engine_kwargs(url: str) -> dict[str, Any]:
    """引擎参数。

    **`sqlite:///:memory:` 必须用 `StaticPool`**：默认连接池下每个连接是一个
    **独立的**内存库 —— 建表在连接 A，查询在连接 B 就是 `no such table`
    （实测踩过：trace 表建了但查不到）。

    `StaticPool` 全程复用同一个连接，`memory` 才名副其实。
    """
    from sqlalchemy.pool import StaticPool

    if ":memory:" in url:
        return {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}}
    return {}


class Database:
    """数据库大门：异步引擎 + 建表 + 会话 + 关闭。

    **跨事件循环自动重建连接池**：`AsyncEngine` 的连接在建立时绑定当时的事件
    循环，而 `Agent.run_sync()` 每次调用都新建一个循环（`asyncio.run`）。同一个
    `Database` 被第二次 `run_sync` 使用时，旧连接属于已关闭的循环，直接复用会报
    `Task ... got Future attached to a different loop`。

    所以每次进入 IO 前检查当前循环，变了就丢掉旧 engine、按同一 URL 重建。
    长驻服务用 `run()`（一个循环），永远不会触发重建。
    """

    def __init__(self, url: str) -> None:
        self._url = url
        self._engine: AsyncEngine = create_async_engine(url, **_engine_kwargs(url))
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def url(self) -> str:
        return self._url

    @property
    def backend(self) -> str:
        """按 URL 推断检索后端名（`sqlite` / `postgres` / `opengauss`）。

        为什么需要：`create_vector_store` / `create_keyword_index` 要显式 backend，
        但调用方往往只有 `Database`。让 `Database` 自己回答，少一个必填参数。
        """
        scheme = self._url.split(":", 1)[0].split("+", 1)[0].lower()
        if scheme in ("postgresql", "postgres"):
            return "postgres"
        if scheme == "opengauss":
            return "opengauss"
        return "sqlite"

    async def _ensure_loop(self) -> None:
        """当前循环变化时重建 engine（旧连接池属于已关闭的循环，不能复用）。"""
        loop = asyncio.get_running_loop()
        if self._loop is loop:
            return
        if self._loop is not None:
            # 旧 engine 的连接绑在已结束的循环上：dispose 可能失败，忽略即可
            # （连接随旧循环关闭一并失效，GC 时回收）。
            try:
                await self._engine.dispose()
            except Exception:  # noqa: BLE001 — 旧循环的连接本来就不该再用
                pass
            self._engine = create_async_engine(self._url)
        self._loop = loop

    async def create_tables(self) -> None:
        """创建缺失的表，并给已存在的表**补缺失的列**。

        补列只做 `ADD COLUMN`（SQLite / PostgreSQL 都支持），不重建表——
        已有数据的库升级时不会丢历史。
        """
        await self._ensure_loop()
        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(_add_missing_columns)

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession, None]:
        """提供一个异步会话（上下文管理器）。"""
        await self._ensure_loop()
        factory = async_sessionmaker(self._engine, expire_on_commit=False)
        async with factory() as session:
            yield session

    async def close(self) -> None:
        """释放连接池。"""
        await self._engine.dispose()

    def __getattr__(self, name: str) -> Any:
        """未预期的属性访问明确报错（避免静默拿到内部 engine）。"""
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")


def _add_missing_columns(sync_conn: Any) -> None:
    """给已存在的表补缺失列。

    **以后加字段时在这里登记**：`(表名, 列名, DDL 类型与默认值)`。

    `Base.metadata.create_all` 只建**缺的表**，不会给已存在的表加列 ——
    漏登记的结果是「新代码插入旧表 → 500」（实测：`feedback.marked`）。
    """
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy import text

    inspector = sa_inspect(sync_conn)
    existing = set(inspector.get_table_names())
    for table, column, ddl in (
        ("sessions", "name", "VARCHAR(200) DEFAULT ''"),
        # 「标记」是书签，和 rating（up/down）正交
        ("feedback", "marked", "BOOLEAN DEFAULT FALSE NOT NULL"),
        # 会话级配置：哪个 agent / 记忆开关 / 追加的语料库
        ("sessions", "agent_id", "VARCHAR(64) DEFAULT ''"),
        ("sessions", "memory_enabled", "BOOLEAN DEFAULT TRUE NOT NULL"),
        ("sessions", "knowledge_corpora", "TEXT DEFAULT '[]'"),
        # `as_tool` 子 run 归属（NULL = 普通会话；非 NULL 的默认不在列表里）
        ("sessions", "parent_session_id", "VARCHAR(255)"),
        # 护栏 per-user：主键自带用户前缀，这列只用于过滤/索引
        ("guardrail_instances", "user_id", "VARCHAR(64) DEFAULT 'local'"),
        # span 状态三档：ok / warn（护栏修正）/ error
        ("trace_spans", "status", "VARCHAR(10) DEFAULT 'ok'"),
        # traces 反规范化聚合（列表页免扫 spans + 解析 JSON）
        ("traces", "duration_ms", "FLOAT DEFAULT 0"),
        ("traces", "input_tokens", "BIGINT DEFAULT 0"),
        ("traces", "output_tokens", "BIGINT DEFAULT 0"),
        ("traces", "cache_read_tokens", "BIGINT DEFAULT 0"),
        ("traces", "cost_usd", "FLOAT DEFAULT 0"),
        ("traces", "errors", "INTEGER DEFAULT 0"),
        ("traces", "warns", "INTEGER DEFAULT 0"),
        ("traces", "status", "VARCHAR(10) DEFAULT 'ok'"),
    ):
        if table not in existing:
            continue
        if column in {c["name"] for c in inspector.get_columns(table)}:
            continue
        sync_conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
