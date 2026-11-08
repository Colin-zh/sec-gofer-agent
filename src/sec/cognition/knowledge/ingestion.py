"""录入：切分 → 嵌入 → 索引（content_hash 幂等）。"""

from __future__ import annotations

import hashlib

from sqlalchemy import select

from sec.storage.models import KnowledgeRow


def content_hashes(texts: list[str]) -> list[str]:
    """逐块的 content_hash（用于幂等去重）。"""
    return [hashlib.sha256(t.encode()).hexdigest() for t in texts]


async def content_hash_exists(db, content_hash: str) -> bool:
    """查询 content_hash 列，判断是否已导入（持久化幂等，不依赖内存）。"""
    async with db.session() as s:
        stmt = select(KnowledgeRow.id).where(KnowledgeRow.content_hash == content_hash)
        return (await s.execute(stmt)).scalar_one_or_none() is not None
