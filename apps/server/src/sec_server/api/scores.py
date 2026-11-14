"""评分（Scores）与评论（Comments）—— 对齐 Langfuse 的标注体系。

## 为什么两张表而不是一张

- **Score** 是**可聚合的量化结果**（`accuracy=0.9`）：要能按 name 求均值、
  按时间画趋势、和 `evaluation/` 的自动评估写进同一张表。
- **Comment** 是**自由文本讨论**（「这里的工具调用多余了」）：不可聚合，
  多了还要支持已读/回复。

塞一起会让「求某指标均值」变成先过滤再解析文本，得不偿失。

## 三种 value 类型（和 Langfuse 一致）

| `data_type` | 存哪 | 例 |
| --- | --- | --- |
| `NUMERIC` | `value`（float） | `accuracy = 0.9` |
| `BOOLEAN` | `string_value`（`"true"`/`"false"`） | `helpful = true` |
| `CATEGORICAL` | `string_value` | `tone = "friendly"` |

**为什么 BOOLEAN 不也存 `value`**：`value` 是 float，布尔用 1/0 会出现
「求均值时把 true 当成 1」这种语义错位；而且 UI 上要显示 `true` 而不是 `1`。

## `span_id` 为空 = 打在整条 trace 上

和 Langfuse 一样：既能给整条 run 打分（「这次会话整体如何」），也能给单个
span 打分（「这次工具调用准不准」）。
"""

from __future__ import annotations

import time
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import Float, Index, String, Text, delete, select
from sqlalchemy.orm import Mapped, mapped_column

from sec.storage.models import Base
from sec.utils.id import new_id
from sec_server.deps import UserDep

router = APIRouter(tags=["scores"])

ScoreType = Literal["NUMERIC", "BOOLEAN", "CATEGORICAL"]


# ── 表 ──────────────────────────────────────────────────


class ScoreRow(Base):
    """一条评分。"""

    __tablename__ = "scores"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    span_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    """空 = 打在整条 trace 上。"""
    name: Mapped[str] = mapped_column(String(100), index=True)
    """指标名（`accuracy` / `helpful` / `tone`）。"""
    data_type: Mapped[str] = mapped_column(String(16), default="NUMERIC")
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    """`NUMERIC` 用。"""
    string_value: Mapped[str | None] = mapped_column(String(200), nullable=True)
    """`BOOLEAN` / `CATEGORICAL` 用。"""
    comment: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default="ANNOTATION")
    """`ANNOTATION`（人工）/ `EVAL`（自动评估，预留给 `evaluation/`）。"""
    user_id: Mapped[str] = mapped_column(String(100), default="local", index=True)
    created_at: Mapped[float] = mapped_column(Float, default=0.0)

    __table_args__ = (Index("ix_scores_trace_span", "trace_id", "span_id"),)


class CommentRow(Base):
    """一条评论。"""

    __tablename__ = "comments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    span_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    text: Mapped[str] = mapped_column(Text, default="")
    user_id: Mapped[str] = mapped_column(String(100), default="local", index=True)
    created_at: Mapped[float] = mapped_column(Float, default=0.0)

    __table_args__ = (Index("ix_comments_trace_span", "trace_id", "span_id"),)


# ── 出参 ────────────────────────────────────────────────


class ScoreOut(BaseModel):
    id: str
    trace_id: str
    span_id: str | None
    name: str
    data_type: ScoreType
    value: float | None
    """`NUMERIC` 时为数字，其余为 None。"""
    string_value: str | None
    """`BOOLEAN` / `CATEGORICAL` 时为字符串。"""
    comment: str
    source: str
    user_id: str
    created_at: float


class CommentOut(BaseModel):
    id: str
    trace_id: str
    span_id: str | None
    text: str
    user_id: str
    created_at: float


class ScoreBody(BaseModel):
    trace_id: str
    span_id: str | None = None
    name: str = Field(min_length=1, max_length=100)
    data_type: ScoreType = "NUMERIC"
    value: float | None = None
    string_value: str | None = None
    comment: str = ""


class CommentBody(BaseModel):
    trace_id: str
    span_id: str | None = None
    text: str = Field(min_length=1)


def _score_out(row: ScoreRow) -> ScoreOut:
    return ScoreOut(
        id=row.id,
        trace_id=row.trace_id,
        span_id=row.span_id,
        name=row.name,
        data_type=row.data_type,  # type: ignore[arg-type]
        value=row.value,
        string_value=row.string_value,
        comment=row.comment,
        source=row.source,
        user_id=row.user_id,
        created_at=row.created_at,
    )


def _comment_out(row: CommentRow) -> CommentOut:
    return CommentOut(
        id=row.id,
        trace_id=row.trace_id,
        span_id=row.span_id,
        text=row.text,
        user_id=row.user_id,
        created_at=row.created_at,
    )


# ── 端点 ────────────────────────────────────────────────


@router.post("/scores", status_code=status.HTTP_201_CREATED)
async def create_score(body: ScoreBody, request: Request, user: UserDep) -> ScoreOut:
    """打一个分。`span_id` 为空 = 打整条 trace。"""
    if body.data_type == "NUMERIC" and body.value is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "NUMERIC 必须给 value")
    if body.data_type != "NUMERIC" and not body.string_value:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{body.data_type} 必须给 string_value")
    db = _db(request)
    row = ScoreRow(
        id=new_id(),
        trace_id=body.trace_id,
        span_id=body.span_id,
        name=body.name,
        data_type=body.data_type,
        value=body.value,
        string_value=body.string_value,
        comment=body.comment,
        source="ANNOTATION",
        user_id=user,
        created_at=time.time(),
    )
    async with db.session() as s:
        s.add(row)
        await s.commit()
    return _score_out(row)


@router.get("/scores")
async def list_scores(
    request: Request,
    trace_id: str | None = Query(default=None),
    span_id: str | None = Query(default=None),
) -> dict[str, list[ScoreOut]]:
    db = _db(request)
    async with db.session() as s:
        stmt = select(ScoreRow).order_by(ScoreRow.created_at.desc())
        if trace_id:
            stmt = stmt.where(ScoreRow.trace_id == trace_id)
        if span_id is not None:
            stmt = stmt.where(ScoreRow.span_id == span_id)
        rows = (await s.execute(stmt)).scalars().all()
    return {"items": [_score_out(row) for row in rows]}


@router.delete("/scores/{score_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_score(score_id: str, request: Request) -> None:
    db = _db(request)
    async with db.session() as s:
        await s.execute(delete(ScoreRow).where(ScoreRow.id == score_id))
        await s.commit()


@router.post("/comments", status_code=status.HTTP_201_CREATED)
async def create_comment(body: CommentBody, request: Request, user: UserDep) -> CommentOut:
    db = _db(request)
    row = CommentRow(
        id=new_id(),
        trace_id=body.trace_id,
        span_id=body.span_id,
        text=body.text,
        user_id=user,
        created_at=time.time(),
    )
    async with db.session() as s:
        s.add(row)
        await s.commit()
    return _comment_out(row)


@router.get("/comments")
async def list_comments(
    request: Request,
    trace_id: str | None = Query(default=None),
    span_id: str | None = Query(default=None),
) -> dict[str, list[CommentOut]]:
    db = _db(request)
    async with db.session() as s:
        stmt = select(CommentRow).order_by(CommentRow.created_at.desc())
        if trace_id:
            stmt = stmt.where(CommentRow.trace_id == trace_id)
        if span_id is not None:
            stmt = stmt.where(CommentRow.span_id == span_id)
        rows = (await s.execute(stmt)).scalars().all()
    return {"items": [_comment_out(row) for row in rows]}


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(comment_id: str, request: Request) -> None:
    db = _db(request)
    async with db.session() as s:
        await s.execute(delete(CommentRow).where(CommentRow.id == comment_id))
        await s.commit()


def _db(request: Request) -> Any:  # noqa: ANN401
    """从 app.state 取 `Database`（和别的路由一致，不额外建连接池）。"""
    return request.app.state.store.database


__all__ = ["router", "ScoreRow", "CommentRow"]
