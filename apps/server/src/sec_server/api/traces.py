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
    # ── 列表行上直接显示的聚合值（从 spans 汇总，见 `TraceStore.list_traces`）──
    duration_ms: float | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    errors: int = 0
    """出错的 span 数。"""
    warns: int = 0
    """被护栏修正（`fix`）的 span 数 —— **不是错**。"""
    status: str = "ok"
    """`ok` / `warn`（只有护栏修正）/ `error`（有错误 span 或 stop_reason=error）。"""


class SpanOut(BaseModel):
    id: str
    parent_id: str | None
    kind: str
    name: str
    started_at: float
    ended_at: float | None
    attrs: dict[str, Any]
    status: str = "ok"
    """`ok` / `warn` / `error`。"""
    error: str | None


class TraceDetailOut(TraceOut):
    spans: list[SpanOut]


class TracesOut(BaseModel):
    items: list[TraceOut]


@router.get("/traces")
async def list_traces(
    store: TraceStoreDep,
    session_id: str | None = Query(default=None),
    user_id: str | None = Query(default=None),
    status: str | None = Query(default=None, description="`ok` / `error`"),
    since: float | None = Query(default=None, description="起始时间（epoch 秒）"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> TracesOut:
    if store is None:
        return TracesOut(items=[])
    rows = await store.list_traces(
        session_id=session_id,
        user_id=user_id,
        status=status,
        since=since,
        limit=limit,
        offset=offset,
    )
    return TracesOut(items=[TraceOut(**row) for row in rows])


@router.get("/traces/stats")
async def trace_stats(
    store: TraceStoreDep,
    user_id: str | None = Query(default=None),
    since: float | None = Query(default=None),
    session_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """顶部统计卡：runs / p50 / p95 / 错误率 / token / 成本。"""
    if store is None:
        return {
            "runs": 0,
            "p50_ms": None,
            "p95_ms": None,
            "error_rate": 0.0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "warns": 0,
        }
    return await store.stats(since=since, user_id=user_id, session_id=session_id)


@router.get("/traces/facets")
async def trace_facets(
    store: TraceStoreDep, since: float | None = Query(default=None)
) -> dict[str, Any]:
    """筛选面板的每组选项 + 命中计数。"""
    if store is None:
        return {"users": {}, "status": {}, "kinds": {}, "total": 0}
    return await store.facets(since=since)


@router.get("/traces/histogram")
async def trace_histogram(
    store: TraceStoreDep,
    since: float | None = Query(default=None),
    buckets: int = Query(default=24, ge=4, le=96),
) -> dict[str, Any]:
    """中栏顶部的柱状图（按时间分桶的 run 数）。"""
    if store is None:
        return {"items": []}
    return {"items": await store.histogram(since=since, buckets=buckets)}


@router.get("/traces/users")
async def trace_users(store: TraceStoreDep) -> dict[str, Any]:
    """筛选下拉：出现过 trace 的用户。"""
    if store is None:
        return {"items": []}
    return {"items": await store.list_users()}


@router.get("/traces/by-session/{session_id}")
async def trace_by_session(session_id: str, store: TraceStoreDep) -> dict[str, Any]:
    """子 run（`as_tool`）的 session → 它所在的 trace + 该 run 的 span 子树。

    子 run **没有独立 trace 行**（整棵 run 树落成一条，子 run 以嵌套 `run` span
    的形式在里面），所以委托 span 上的 `attrs.sub_session` 靠这个接口才能解析：
    `spans` 就是该子 run 的整棵子树（= 委托 span 的孩子）。

    **必须声明在 `/traces/{trace_id}` 之前**，否则会被它吃掉。
    """
    if store is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "trace store 未启用（没有数据库）")
    body = await store.trace_of_session(session_id)
    if body is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no trace contains session: {session_id}")
    return body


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
