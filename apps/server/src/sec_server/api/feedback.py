"""用户反馈（点赞/点踩）。

设计见 `docs/notes/SecGoferServer/feedback.md`。

**为什么 server 自己建表**：反馈要能按 `rating` / `reason` / 时间聚合，
存进 `Message.metadata` 的 JSON 里查不了。SDK 不提供——这是产品数据，不是运行时状态。
"""

from __future__ import annotations

import time
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import Index, String, Text, delete, func, select
from sqlalchemy.orm import Mapped, mapped_column

from sec.storage.models import Base
from sec.utils.id import new_id
from sec_server.deps import StoreDep, UserDep

router = APIRouter(tags=["feedback"])


# ── ORM ────────────────────────────────────────────────


class FeedbackRow(Base):
    """一条评价。`(entry_id, user_id)` 唯一 —— 一人一条消息只有一个当前态度。"""

    __tablename__ = "feedback"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(255), index=True)
    entry_id: Mapped[str] = mapped_column(String(255))
    user_id: Mapped[str] = mapped_column(String(100), index=True)
    rating: Mapped[str] = mapped_column(String(8))  # up / down / "" (只标记没评价)
    marked: Mapped[bool] = mapped_column(default=False)  # 「标记」：书签，和赞踩正交
    reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[float] = mapped_column(default=0.0)
    updated_at: Mapped[float] = mapped_column(default=0.0)

    __table_args__ = (Index("ux_feedback_entry_user", "entry_id", "user_id", unique=True),)


# `reason` 枚举对齐 SDK 的 `Diagnosis.category`（见 feedback.md 的对照表）
Reason = Literal["wrong_fact", "off_topic", "too_verbose", "tool_misuse", "other"]


# ── 模型 ────────────────────────────────────────────────


class FeedbackBody(BaseModel):
    """`rating` 和 `marked` **互相独立**：可以只点赞、只标记，或两者都有。

    至少传一个；传 `rating=None` 等于撤销评价，传 `marked=False` 等于取消标记。
    """

    rating: Literal["up", "down"] | None = None
    marked: bool | None = None
    reason: Reason | None = None
    comment: str | None = Field(default=None, max_length=2000)


class FeedbackOut(BaseModel):
    entry_id: str
    rating: str
    marked: bool = False
    reason: str | None
    comment: str | None
    updated_at: float


class StatsOut(BaseModel):
    total: int
    up: int
    down: int
    marked: int
    up_rate: float
    reasons: dict[str, int]


# ── 端点 ────────────────────────────────────────────────


@router.put("/sessions/{session_id}/messages/{entry_id}/feedback")
async def put_feedback(
    session_id: str,
    entry_id: str,
    body: FeedbackBody,
    store: StoreDep,
    user_id: UserDep,
) -> FeedbackOut:
    """幂等：重复调用 = 改主意。

    `rating` 和 `marked` 各管各的：只传 `marked` 时不动已有评价，反之亦然。
    """
    # **必须用 `model_fields_set`**：`None` 既表示「不传」也表示「传 null（清除）」，
    # 只看值分不出来。前端「取消点赞」发的就是 `{"rating": null}`（实测 422）。
    provided = body.model_fields_set
    if not provided:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "rating 和 marked 至少传一个")
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"session not found: {session_id}")
    if entry_id not in {entry.id for entry in snapshot.entries}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"entry not found: {entry_id}")

    database = store.database
    if database is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "feedback requires a database backend (not in_memory)"
        )

    now = time.time()
    async with database.session() as session:
        row = (
            await session.execute(
                select(FeedbackRow).where(
                    FeedbackRow.entry_id == entry_id, FeedbackRow.user_id == user_id
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = FeedbackRow(
                id=new_id(),
                session_id=session_id,
                entry_id=entry_id,
                user_id=user_id,
                rating=body.rating or "",
                marked=bool(body.marked),
                reason=body.reason,
                comment=body.comment,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
        else:
            # 只改**显式传了**的字段：
            # - 「只标记」不该把已有评价清掉
            # - `{"rating": null}` 是「取消评价」，要写空串（不是跳过）
            if "rating" in provided:
                row.rating = body.rating or ""
            if "marked" in provided:
                row.marked = bool(body.marked)
            if "reason" in provided:
                row.reason = body.reason
            if "comment" in provided:
                row.comment = body.comment
            row.updated_at = now
        await session.commit()
        return FeedbackOut(
            entry_id=row.entry_id,
            rating=row.rating or "",
            marked=row.marked,
            reason=row.reason,
            comment=row.comment,
            updated_at=row.updated_at,
        )


@router.delete(
    "/sessions/{session_id}/messages/{entry_id}/feedback",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_feedback(
    session_id: str, entry_id: str, store: StoreDep, user_id: UserDep
) -> Response:
    database = store.database
    if database is not None:
        async with database.session() as session:
            await session.execute(
                delete(FeedbackRow).where(
                    FeedbackRow.entry_id == entry_id, FeedbackRow.user_id == user_id
                )
            )
            await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sessions/{session_id}/feedback")
async def list_feedback(session_id: str, store: StoreDep, user_id: UserDep) -> dict[str, Any]:
    database = store.database
    if database is None:
        return {"items": []}
    async with database.session() as session:
        rows = (
            await session.execute(
                select(FeedbackRow).where(
                    FeedbackRow.session_id == session_id, FeedbackRow.user_id == user_id
                )
            )
        ).scalars()
        return {
            "items": [
                FeedbackOut(
                    entry_id=row.entry_id,
                    rating=row.rating or "",
                    marked=row.marked,
                    reason=row.reason,
                    comment=row.comment,
                    updated_at=row.updated_at,
                )
                for row in rows
            ]
        }


@router.get("/feedback/stats")
async def feedback_stats(
    store: StoreDep,
    user_id: UserDep,
    session_id: str | None = Query(default=None),
) -> StatsOut:
    database = store.database
    if database is None:
        return StatsOut(total=0, up=0, down=0, marked=0, up_rate=0.0, reasons={})

    async with database.session() as session:
        base = select(FeedbackRow.rating, func.count()).where(FeedbackRow.user_id == user_id)
        if session_id is not None:
            base = base.where(FeedbackRow.session_id == session_id)
        rating_rows = (await session.execute(base.group_by(FeedbackRow.rating))).all()

        reason_query = select(FeedbackRow.reason, func.count()).where(
            FeedbackRow.user_id == user_id, FeedbackRow.rating == "down"
        )
        if session_id is not None:
            reason_query = reason_query.where(FeedbackRow.session_id == session_id)
        reason_rows = (await session.execute(reason_query.group_by(FeedbackRow.reason))).all()

        marked_rows = (
            await session.execute(
                select(func.count())
                .select_from(FeedbackRow)
                .where(FeedbackRow.user_id == user_id, FeedbackRow.marked.is_(True))
                .where(*([] if session_id is None else [FeedbackRow.session_id == session_id]))
            )
        ).scalar_one()

    counts = {rating: count for rating, count in rating_rows}
    up, down = counts.get("up", 0), counts.get("down", 0)
    total = up + down
    return StatsOut(
        total=total,
        up=up,
        down=down,
        marked=int(marked_rows),
        up_rate=(up / total) if total else 0.0,
        reasons={reason or "unspecified": count for reason, count in reason_rows},
    )


__all__ = ["FeedbackRow", "router"]
