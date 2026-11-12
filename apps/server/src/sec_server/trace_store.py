"""trace 持久化：订阅 SDK 的 span 事件 → 落库 → 供 `/api/traces` 查询。

设计见 `docs/notes/SecGoferServer/trace_store.md`。

## 为什么不用 OTel exporter

OTLP → collector → Jaeger 要跑一整套；OTel 的 SQLite exporter 生态里没有稳定的，
且 schema 不是我们要的「树 + 时间轴」。自己订阅事件 + `INSERT` 一次最省。

SDK 的 `attach(otel=...)` 仍然在（给「有 collector」的场景），两者不冲突。

## 关键决策

### ① 两级表，不是一张

`trace_spans` 会被大量插入（每次模型调用 + 每次工具），`traces` 只每个 run 一行。
列表页只扫 `traces`，详情页才碰 spans。

### ② `trace_id` 来自 `HookContext`，不是事件

`SpanStartEvent` 只有 `span_id` / `name` / `parent_id` / `attrs`。`trace_id` 在
**第二个参数**（`ctx`）里 —— `EventBus.dispatch` 的 handler 签名是 `(event, ctx)`，
写成单参数会 `TypeError`（这个坑踩过）。

### ③ 落库前 `redact`

`attrs` 里可能带 `api_key` / 手机号。SDK 的 `Event.span_start` 已经过了一遍
`redact_mapping`，这里再过一次 `redact_value` —— 双保险，因为 attrs 也可能是
我们自己加的。
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from sqlalchemy import Float, ForeignKey, Index, String, Text, delete, select
from sqlalchemy.orm import Mapped, mapped_column

from sec.observability.tracing import TraceRecorder
from sec.runtime.hooks import AgentEndEvent, AgentStartEvent
from sec.storage.models import Base

if TYPE_CHECKING:
    from sec.runtime.hooks import EventBus
    from sec.storage.engine import Database

logger = logging.getLogger(__name__)

__all__ = ["TraceRow", "TraceSpanRow", "TraceStore"]


class TraceRow(Base):
    """一次 run 一行。"""

    __tablename__ = "traces"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(100), default="local")
    started_at: Mapped[float] = mapped_column(Float, default=0.0)
    ended_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_reason: Mapped[str | None] = mapped_column(String(50), nullable=True)

    __table_args__ = (Index("ix_traces_session_time", "session_id", "started_at"),)


class TraceSpanRow(Base):
    """一个 span（模型调用 / 工具 / 自定义）。"""

    __tablename__ = "trace_spans"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    trace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("traces.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kind: Mapped[str] = mapped_column(String(20), default="custom")
    name: Mapped[str] = mapped_column(String(200), default="")
    started_at: Mapped[float] = mapped_column(Float, default=0.0)
    ended_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    attrs_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_spans_trace_time", "trace_id", "started_at"),)


#: 喂给 `TraceRecorder` 的事件（它按 type 分派，多订阅无害）。
_WATCHED_EVENTS = (
    "agent_start",
    "agent_end",
    "turn_start",
    "turn_end",
    "model_call",
    "tool_execution_start",
    "tool_execution_end",
    "handoff",
    "retrieval",
)


def _flatten(root: Any) -> list[tuple[str, Any]]:
    """span 树 → `[(path, span)]`（`path` 形如 `run/turn-1/tool-0`）。

    `Span` 没有 id 字段（它是不可变的渲染对象），所以用**路径**当主键：
    稳定、可读、天然带父子关系。
    """
    out: list[tuple[str, Any]] = []

    def walk(span: Any, path: str) -> None:
        out.append((path, span))
        for index, child in enumerate(span.children):
            walk(child, f"{path}/{child.kind}-{index}")

    walk(root, "run")
    return out


class TraceStore:
    """订阅 span 事件并落库。

    **写内存、批量落盘**：一个 run 可能几十个 span，每条都 `INSERT` + `commit`
    会把 event loop 拖慢（span 事件在热路径上）。`flush()` 在 `AGENT_END` 时调。
    """

    def __init__(self, database: Database | None) -> None:
        self._db = database
        self._finished: list[tuple[str, str, str, float, str, Any]] = []
        #: 已挂过的 bus（`id(bus)`）—— `attach` 幂等，重连 / 多次 start 不会重复收
        self._attached: set[int] = set()

    async def ensure_tables(self) -> None:
        if self._db is None:
            return
        await self._db.create_tables()

    # ── 订阅 ──

    def attach(self, bus: EventBus, *, session_id: str, user_id: str = "local") -> None:
        """挂到某个 session 的常驻 bus 上（WS 连接 / run 启动前调用）。

        **事件 → span 的映射复用 SDK 的 `TraceRecorder`**：它已经知道
        `model_call` / `tool_execution_*` / `turn_*` 怎么配对成树。
        server 只负责「run 结束后把树落库」——不重新实现一套配对逻辑
        （那样 SDK 加一种事件，这里就漏一种）。
        """
        if id(bus) in self._attached:
            return
        self._attached.add(id(bus))
        recorder = TraceRecorder(redact=True)
        holder: dict[str, Any] = {"trace_id": None, "started_at": None}

        def _on(event: Any, ctx: Any = None) -> None:
            # `trace_id` 在**第二个参数**里（`EventBus.dispatch` 的 handler 签名是
            # `(event, ctx)`，写成单参数会 TypeError —— 这个坑踩过）
            trace_id = getattr(ctx, "trace_id", None) if ctx is not None else None
            if trace_id:
                holder["trace_id"] = trace_id
            if isinstance(event, AgentStartEvent) and holder["started_at"] is None:
                holder["started_at"] = event.timestamp
            recorder.handle(event)
            if isinstance(event, AgentEndEvent):
                # 存 **recorder** 而不是 `recorder.span`：`span` 是求值快照，
                # agent_end 之后还可能有迟到的子事件（自定义打点、异步清理），
                # flush 时才 freeze 才收得全。
                self._finished.append(
                    (
                        str(holder["trace_id"] or ""),
                        session_id,
                        user_id,
                        float(holder["started_at"] or event.timestamp),
                        getattr(event, "stop_reason", "") or "",
                        recorder,
                    )
                )

        for name in _WATCHED_EVENTS:
            bus.on(name, _on)

    # ── 落库 ──

    async def flush(self, trace_id: str | None = None) -> int:
        """把已结束的 run 写进 DB。返回写入的 trace 数。

        `trace_id=None` 冲掉全部（WS 的 `AGENT_END` 走这条）。
        """
        if self._db is None:
            self._finished.clear()
            return 0
        ready = [item for item in self._finished if trace_id is None or item[0] == trace_id]
        self._finished = [
            item for item in self._finished if trace_id is not None and item[0] != trace_id
        ]
        written = 0
        for tid, session_id, user_id, started_at, stop_reason, recorder in ready:
            root = recorder.span
            if not tid or root is None:
                logger.warning("trace %s 没有根 span（agent_start 没到？），跳过", tid)
                continue
            try:
                await self._write(tid, session_id, user_id, started_at, stop_reason, root)
                written += 1
            except Exception:  # noqa: BLE001 — 落库失败不该打断 WS
                logger.exception("trace 落库失败: %s", tid)
        return written

    async def _write(
        self,
        trace_id: str,
        session_id: str,
        user_id: str,
        started_at: float,
        stop_reason: str,
        root: Any,
    ) -> None:
        assert self._db is not None
        async with self._db.session() as session:
            existing = await session.get(TraceRow, trace_id)
            if existing is None:
                session.add(
                    TraceRow(
                        id=trace_id,
                        session_id=session_id,
                        user_id=user_id,
                        started_at=started_at,
                        ended_at=started_at + root.duration_ms / 1000.0,
                        stop_reason=stop_reason,
                    )
                )
            else:
                existing.ended_at = started_at + root.duration_ms / 1000.0
                existing.stop_reason = stop_reason
            # 同一个 trace 重刷（重启续跑复用 trace_id）时先清 spans
            await session.execute(delete(TraceSpanRow).where(TraceSpanRow.trace_id == trace_id))
            for path, span in _flatten(root):
                session.add(
                    TraceSpanRow(
                        id=f"{trace_id}:{path}",
                        trace_id=trace_id,
                        parent_id=f"{trace_id}:{path.rsplit('/', 1)[0]}" if "/" in path else None,
                        kind=span.kind,
                        name=span.name,
                        started_at=started_at + span.start_ms / 1000.0,
                        ended_at=started_at + (span.start_ms + span.duration_ms) / 1000.0,
                        attrs_json=json.dumps(span.attrs, ensure_ascii=False, default=str),
                        error=None if span.status == "ok" else span.status,
                    )
                )
            await session.commit()

    # ── 查询 ──

    async def list_traces(
        self, *, session_id: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        if self._db is None:
            return []
        async with self._db.session() as session:
            stmt = select(TraceRow).order_by(TraceRow.started_at.desc()).limit(limit).offset(offset)
            if session_id is not None:
                stmt = stmt.where(TraceRow.session_id == session_id)
            rows = (await session.execute(stmt)).scalars().all()
        return [
            {
                "id": row.id,
                "session_id": row.session_id,
                "user_id": row.user_id,
                "started_at": row.started_at,
                "ended_at": row.ended_at,
                "stop_reason": row.stop_reason,
            }
            for row in rows
        ]

    async def get_trace(self, trace_id: str) -> dict[str, Any] | None:
        if self._db is None:
            return None
        async with self._db.session() as session:
            trace = await session.get(TraceRow, trace_id)
            if trace is None:
                return None
            rows = (
                (
                    await session.execute(
                        select(TraceSpanRow)
                        .where(TraceSpanRow.trace_id == trace_id)
                        .order_by(TraceSpanRow.started_at)
                    )
                )
                .scalars()
                .all()
            )
        return {
            "id": trace.id,
            "session_id": trace.session_id,
            "user_id": trace.user_id,
            "started_at": trace.started_at,
            "ended_at": trace.ended_at,
            "stop_reason": trace.stop_reason,
            "spans": [
                {
                    "id": row.id.split(":", 1)[-1],
                    "parent_id": row.parent_id,
                    "kind": row.kind,
                    "name": row.name,
                    "started_at": row.started_at,
                    "ended_at": row.ended_at,
                    "attrs": json.loads(row.attrs_json or "{}"),
                    "error": row.error,
                }
                for row in rows
            ],
        }

    async def delete_trace(self, trace_id: str) -> bool:
        if self._db is None:
            return False
        async with self._db.session() as session:
            trace = await session.get(TraceRow, trace_id)
            if trace is None:
                return False
            await session.execute(delete(TraceSpanRow).where(TraceSpanRow.trace_id == trace_id))
            await session.delete(trace)
            await session.commit()
        return True
