"""用户（租户）管理：列出 / 切换 / 删除。

## 为什么没有 users 表

身份由**反代 / 登录层**决定（`X-Sec-User` header、WS 的 `?user=`）。SDK 只知道
「哪些 id 建过会话」——凭空造一张 users 表会和上游身份源不一致（用户在别处被
删了，这里还留着）。

所以「用户列表」= `list_users()` 从 `sessions` 聚合 distinct `user_id`。

**代价**：从没建过会话的用户不会出现在列表里。对它来说「新增用户」就是直接在
选择框里输一个新名字（第一次发消息时自动出现），不需要注册流程。

## 删除用户

删的是**他的全部数据**：会话（含消息树）、记忆、知识。这是不可逆的 ——
前端要二次确认。

**公共知识不删**：`public` scope 的文档是所有人的，删一个用户不该把它带走。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from sec.cognition.block import PUBLIC_SCOPE
from sec_server.deps import CognitionDep, StoreDep, UserDep

router = APIRouter(tags=["users"])

#: 内置默认用户：本地开发的起点 / 无身份头时的兜底。
#: **永远不可删** —— 删了它，没配身份的请求就落不到任何地方。
DEFAULT_USER = "local"


class UserOut(BaseModel):
    id: str
    sessions: int
    current: bool = False
    locked: bool = False
    """内置用户（`local`）—— 不可删除。"""


class UsersOut(BaseModel):
    items: list[UserOut]


class UserDeletedOut(BaseModel):
    user_id: str
    sessions: int
    memories: int
    documents: int


@router.get("/users")
async def list_users(store: StoreDep, user_id: UserDep) -> UsersOut:
    """出现过的用户（按最近活跃倒序）。当前用户在列表里标记 `current`。"""
    ids = list(await store.list_users())
    if user_id not in ids:
        # 当前身份还没建过会话 —— 也要出现，否则选择框里看不到自己
        ids.insert(0, user_id)
    items: list[UserOut] = []
    for uid in ids:
        summaries = await store.list_sessions(user_id=uid, limit=1)
        # `list_sessions` 带 limit=1 拿不到总数；这里只用来判断「有没有会话」。
        # 真·总数走 `/sessions?user=` 的返回长度，管理界面不需要精确计数。
        items.append(
            UserOut(
                id=uid,
                sessions=len(summaries),
                current=uid == user_id,
                locked=uid == DEFAULT_USER,
            )
        )
    return UsersOut(items=items)


@router.delete("/users/{target}")
async def delete_user(
    target: str, store: StoreDep, cognition: CognitionDep, user_id: UserDep
) -> UserDeletedOut:
    """删掉一个用户和他名下的**全部数据**。

    不能删自己（会立刻变成「刚进来就有东西消失」的困惑状态）——
    要删自己先切到别的用户。
    """
    if target == DEFAULT_USER:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"{DEFAULT_USER!r} 是内置默认用户，不能删除",
        )
    if target == user_id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "不能删除当前用户；先切换到别的用户再删",
        )
    if not target.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "user_id 不能为空")

    # **包含子 run**：`as_tool` 委派出的子会话也是这个用户的数据，
    # 会话列表默认不列它们，但删用户时必须一起清掉（否则留孤儿）。
    sessions = await store.list_sessions(user_id=target, limit=200, include_subruns=True)
    removed_sessions = 0
    for summary in sessions:
        snapshot = await store.load(summary.id, user_id=target)
        if snapshot is None:
            continue
        try:
            await store.delete(summary.id, snapshot.version)
            removed_sessions += 1
        except Exception:  # noqa: BLE001 — 单条失败不该中断整批
            continue

    memories = 0
    documents = 0
    if cognition is not None:
        memories = await _purge_memories(cognition, target)
        documents = await _purge_knowledge(cognition, target)

    return UserDeletedOut(
        user_id=target,
        sessions=removed_sessions,
        memories=memories,
        documents=documents,
    )


async def _purge_memories(cognition: Any, scope: str) -> int:
    """删该 scope 的全部记忆（语义 + 情节）。"""
    memory = cognition.memory
    if memory is None:
        return 0
    rows, total = await memory.list_entries(scopes=(scope,), limit=10_000)
    if total == 0:
        return 0
    return await memory.delete_entries(
        scopes=(scope,), ids=tuple(str(row.get("id")) for row in rows)
    )


async def _purge_knowledge(cognition: Any, scope: str) -> int:
    """删该用户**私有**的知识文档。

    `public` 的文档属于所有人 —— 传 `scopes=(scope,)` 就不会碰到它们
    （`delete_document` 按传入的 scope 过滤）。
    """
    knowledge = cognition.knowledge
    if knowledge is None or scope == PUBLIC_SCOPE:
        return 0
    rows = await knowledge.list_rows(scopes=(scope,), limit=10_000)
    document_ids = {str(row.get("document_id")) for row in rows if row.get("document_id")}
    removed = 0
    for document_id in document_ids:
        removed += await knowledge.delete_document(document_id, scopes=(scope,))
    return removed


__all__ = ["router"]
