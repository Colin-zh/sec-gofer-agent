"""向量存储支持的 store 基类：收敛通用准备逻辑。"""

from __future__ import annotations

from sec.storage.vector_store import Vector, VectorStore


class VectorStoreBacked:
    """基于 VectorStore 的 store 基类（semantic/episodic 复用）。"""

    def __init__(self, vector_store: VectorStore) -> None:
        self._store = vector_store

    async def prepare(self, content: str) -> Vector:
        """预计算向量（事务外，供 add_prepared 复用，避免重复 embed）。"""
        return await self._store.prepare(content)
