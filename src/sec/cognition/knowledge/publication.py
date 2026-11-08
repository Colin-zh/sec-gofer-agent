"""发布：版本切换与旧版本归档（下线旧 chunk）。

**为什么单独一个模块**：发布是**破坏性管理操作**（会让旧内容退出检索），
与「录入」的幂等追加语义不同，权限与审计要求也不同。
"""

from __future__ import annotations

import time


async def archive_document(store, document_id: str, *, scopes: tuple[str, ...]) -> int:
    """把该文档现存 chunk 标记过期；返回归档条数。

    `scopes` 必填：多租户下漏传会连带归档**他人的同名文档**。
    用 `document_id=` 走 SQL WHERE 精确过滤，而不是拿 `document_id` 当查询做向量检索。
    """
    if not scopes:
        raise ValueError("knowledge scopes must not be empty")
    if not document_id.strip():
        raise ValueError("document_id must be nonempty")
    hits = await store.search(document_id, top_k=10_000, document_id=document_id, scopes=scopes)
    now = time.time()
    for hit in hits:
        await store.update(hit.id, expires_at=now)
    return len(hits)
