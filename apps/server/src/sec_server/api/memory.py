"""长期记忆的浏览 / 手动写入 / 删除。

数据源是 SDK 的 `Cognition.memory`（`Memory.list_entries` 是给管理界面用的浏览接口，
和 `retrieve()` 那个「给模型看的检索」不是一回事）。

**前置**：lifespan 里 `Cognition.build(embedder=, db=, provider=)` 成功。
没配 embedding 时 `cognition` 是 `None`，端点返回 503 并说明原因 ——
比「空列表」诚实（空列表会被误当成「没有记忆」）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from sec.messages.message import Message
from sec_server.deps import CognitionDep, UserDep

router = APIRouter(tags=["memory"])


class MemoryEntryOut(BaseModel):
    id: str
    kind: str
    """`semantic`（事实/偏好）或 `episodic`（事件）。"""
    content: str
    type: str = ""
    source: str | None = None
    scope: str = ""
    subject: str | None = None
    confidence: str = ""
    updated_at: float = 0.0


class MemoriesOut(BaseModel):
    items: list[MemoryEntryOut]
    total: int


class RememberBody(BaseModel):
    """手动写一条记忆。

    走 `Memory.remember([Message.user(text)])` —— **走和对话同样的整理管线**
    （去重 / 冲突检测 / 置信度），不是直接 INSERT。手动写和自动写落在一起，
    否则同一件事会有两条不同格式的记录。
    """

    text: str = Field(min_length=1, max_length=4000)
    scope: str = Field(default="", description="空 = 当前用户")


def _require(cognition: Any) -> Any:
    if cognition is None or cognition.memory is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "记忆未启用：需要在 .env 配置 EMBEDDING_BASE_URL / EMBEDDING_MODEL",
        )
    return cognition.memory


def _to_out(row: dict[str, Any]) -> MemoryEntryOut:
    return MemoryEntryOut(
        id=str(row.get("id") or ""),
        kind=str(row.get("kind") or ""),
        content=str(row.get("content") or ""),
        type=str(row.get("type") or ""),
        source=row.get("source") if row.get("source") is None else str(row.get("source")),
        scope=str(row.get("scope") or ""),
        subject=None if row.get("subject") is None else str(row.get("subject")),
        confidence=str(row.get("confidence") or ""),
        updated_at=float(str(row.get("updated_at") or 0.0)),
    )


@router.get("/memories")
async def list_memories(
    cognition: CognitionDep,
    user_id: UserDep,
    kind: str | None = Query(default=None, pattern="^(semantic|episodic)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> MemoriesOut:
    memory = _require(cognition)
    rows, total = await memory.list_entries(
        scopes=(user_id,), kind=kind, limit=limit, offset=offset
    )
    return MemoriesOut(items=[_to_out(row) for row in rows], total=total)


@router.post("/memories", status_code=status.HTTP_201_CREATED)
async def remember(body: RememberBody, cognition: CognitionDep, user_id: UserDep) -> MemoriesOut:
    memory = _require(cognition)
    scope = body.scope or user_id
    await memory.remember([Message.user(body.text)], scope=scope)
    rows, total = await memory.list_entries(scopes=(scope,), limit=1, offset=0)
    return MemoriesOut(items=[_to_out(row) for row in rows], total=total)


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(memory_id: str, cognition: CognitionDep, user_id: UserDep) -> None:
    memory = _require(cognition)
    deleted = await memory.delete_entries(scopes=(user_id,), ids=(memory_id,))
    if deleted == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"memory not found: {memory_id}")


__all__ = ["router"]
