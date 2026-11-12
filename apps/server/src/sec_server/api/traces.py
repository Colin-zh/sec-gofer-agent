"""执行 trace 的查询端点。

数据来源是 server 自建的 `trace_store`（见 `trace_store.py`），**不是** SDK 的
`TraceRecorder`（那个只在内存里，run 结束就没了）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from sec_server.deps import TraceStoreDep

router = APIRouter(tags=["traces"])


class TraceOut(BaseModel):
    id: str
    session_id: str
    user_id: str
    started_at: float
    ended_at: float | None
    stop_reason: str | None


class SpanOut(BaseModel):
    id: str
    parent_id: str | None
    kind: str
    name: str
    started_at: float
    ended_at: float | None
    attrs: dict[str, Any]
    error: str | None


class TraceDetailOut(TraceOut):
    spans: list[SpanOut]


class TracesOut(BaseModel):
    items: list[TraceOut]


@router.get("/traces")
async def list_traces(
    store: TraceStoreDep,
    session_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> TracesOut:
    if store is None:
        return TracesOut(items=[])
    rows = await store.list_traces(session_id=session_id, limit=limit, offset=offset)
    return TracesOut(items=[TraceOut(**row) for row in rows])


@router.get("/traces/{trace_id}")
async def get_trace(trace_id: str, store: TraceStoreDep) -> TraceDetailOut:
    if store is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "trace store 未启用（没有数据库）")
    body = await store.get_trace(trace_id)
    if body is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"trace not found: {trace_id}")
    return TraceDetailOut(**body)


@router.delete("/traces/{trace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_trace(trace_id: str, store: TraceStoreDep) -> None:
    if store is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "trace store 未启用")
    if not await store.delete_trace(trace_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"trace not found: {trace_id}")


__all__ = ["router"]
