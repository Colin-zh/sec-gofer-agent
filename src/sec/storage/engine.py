"""异步数据库引擎。

负责 SQLAlchemy 异步引擎与连接池的创建、建表、会话与释放。
默认 aiosqlite，URL 换 postgresql+asyncpg 即可切 PostgreSQL。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from sec.storage.models import Base


class Database:
    """数据库大门：异步引擎 + 建表 + 会话 + 关闭。"""

    def __init__(self, url: str) -> None:
        self._engine = create_async_engine(url)

    async def create_tables(self) -> None:
        """创建缺失的表。"""
        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession, None]:
        """提供一个异步会话（上下文管理器）。"""
        factory = async_sessionmaker(self._engine, expire_on_commit=False)
        async with factory() as session:
            yield session

    async def close(self) -> None:
        """释放连接池。"""
        await self._engine.dispose()
