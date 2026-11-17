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
import time
import weakref
from typing import TYPE_CHECKING, Any

from sqlalchemy import BigInteger, Float, ForeignKey, Index, Integer, String, Text, delete, select
from sqlalchemy.orm import Mapped, mapped_column

from sec.observability.tracing import TraceRecorder
from sec.runtime.hooks import AgentEndEvent, AgentStartEvent
from sec.storage.models import Base

if TYPE_CHECKING:
    from sec.runtime.hooks import EventBus
    from sec.storage.engine import Database

logger = logging.getLogger(__name__)

__all__ = ["TraceRow", "TraceSpanRow", "TraceStore"]


def _num(value: Any) -> float:
    """JSON 里的数值可能是 None / str / int，统一成 float。"""
    try:
        return float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _percentile(sorted_values: list[float], q: float) -> float | None:
    """最近秩法取分位（值已排序）。空列表返回 None。"""
    if not sorted_values:
        return None
    index = min(len(sorted_values) - 1, int(round(q * (len(sorted_values) - 1))))
    return sorted_values[index]


class TraceRow(Base):
    """一次 run 一行。

    聚合指标（token / 成本 / 耗时 / status / errors）**反规范化在这里**——
    列表页只扫 `traces` 就够了，不用再拉全量 spans 在 Python 里聚合。
    """

    __tablename__ = "traces"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(100), default="local")
    started_at: Mapped[float] = mapped_column(Float, default=0.0)
    ended_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_reason: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # ── 反规范化聚合（`flush()` 时从 span 树算好，列表页直接读）──
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    warns: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="ok")

    __table_args__ = (Index("ix_traces_session_time", "session_id", "started_at"),)


class TraceSpanRow(Base):
    """一个 span（模型调用 / 工具 / 自定义）。"""

    __tablename__ = "trace_spans"

    # **200 而不是 64**：`id` 是 `{trace_id}:{path}`，`path` 形如
    # `run/turn-0/maintenance-2/embedding-11`（维护阶段嵌套深、序号两位数）。
    # 32(id) + 1 + 35(path) = 68 > 64 → 落库直接
    # `StringDataRightTruncationError`，整个 trace 丢（实测：Howl 的
    # 「个人记忆检索」那一轮完全没有 trace）。
    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    trace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("traces.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    kind: Mapped[str] = mapped_column(String(20), default="custom")
    name: Mapped[str] = mapped_column(String(200), default="")
    started_at: Mapped[float] = mapped_column(Float, default=0.0)
    ended_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    attrs_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(10), default="ok")
    """`ok` / `warn` / `error`。

    **`warn` 不是错**：护栏 `fix` 改写了内容只是「修正过」，不该让整条 run
    变成「出错」（之前把它写进 `error` 列，列表里全是红的）。"""
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    """真正的错误信息（SDK 的 `Span` 目前只有 status，这里基本是 None）。"""

    __table_args__ = (Index("ix_spans_trace_time", "trace_id", "started_at"),)


#: 喂给 `TraceRecorder` 的事件（它按 type 分派，多订阅无害）。
_WATCHED_EVENTS = (
    "agent_start",
    "agent_end",
    "turn_start",
    "turn_steering",  # ← steer 投递的用户输入（写进当前 turn span 的 steering）
    "turn_end",
    "model_call",
    "tool_execution_start",
    "tool_execution_end",
    "handoff",
    "retrieve_started",  # ← 之前写的是 `"retrieval"`（**不存在的事件名**），
    "retrieve_completed",  #    所以 `retrieve` span 从来没落过库
    "guardrail_triggered",  # → span 上是 `guardrail` 类型，trace 页能看到
    # **自定义 span**（`span()` / `async with span()`）：维护父 span、git 操作、
    # embedding 调用都走这条。之前漏了这两个，所有手工打点就都没落库。
    "span_start",
    "span_end",
    # TTFT / 首正文 token 只在 `message_end` 里（`model_call` 拿到时流已结束）。
    # 不订阅的话 `TraceRecorder` 收不到这条事件，那两个指标永远不回填。
    "message_end",
)


def _span_span_ms(root: Any) -> float:
    """整棵树的最晚结束时间（ms）。`root.duration_ms` 为 0 时当比例尺用。"""
    best = 0.0
    stack = [root]
    while stack:
        span = stack.pop()
        end = span.start_ms + span.duration_ms
        if end > best:
            best = end
        stack.extend(span.children)
    return best


def _flatten_entities(
    root: Any, roots: dict[str, Any] | None = None, *, main_key: str | None = None
) -> list[tuple[Any, str | None, str]]:
    """span 树 → `[(span, parent_id, run_key)]`，**含挂上来的子 run**。

    以前是按路径拼 `{trace_id}:{path}` 当主键 —— 两个并行的子 run 路径
    完全一样（`run` / `run/turn-1`），**后写的覆盖先写的**（实测丢一半 span）。
    现在每个 span 有自己的 `span_id`（UUID），路径不再参与主键。

    子 run 的根（`parent_id is None`）靠 `attrs.sub_session` 找归属：
    `as_tool` 在委托 span 上记了 `sub_session` = 子 run 的 session，两边对上
    就把它挂到那个 `agent:<name>` span 下 —— 这样一张图能看全整条链路。

    **`run_key`**：该 span 属于哪根 run（主 run = `main_key`，子 run = 它在
    `roots` 里的 key）。落库时要用它查每根 run 自己的 `trace_start`——子 run
    的 `start_ms` 是相对它自己的 `agent_start`，不能全用主 run 的 `started_at`
    当基准，否则子 run 的 span 全被平移到主 run 起点（实测时间线错位）。
    """
    out: list[tuple[Any, str | None, str]] = []
    #: **按 `span_id` 去重**：主 run 可能在 `roots` 里也有（同一个 `session_id`），
    #: 而 `root` 和 `roots[key]` 是两次 `freeze()` 出来的**不同对象** —— 用 `is`
    #: 判断会失效，主 run 被遍历两次 → `trace_spans` 主键冲突 → 整条 trace
    #: 落库失败（实测：`session` 变 `done` 但 `traces` 表一条都没有）。
    seen: set[str] = set()

    # ① 主 run：先建 `sub_session → 委托 span 的 id` 映射
    host: dict[str, str] = {}
    stack = [root]
    while stack:
        span = stack.pop()
        sub = (span.attrs or {}).get("sub_session")
        if sub:
            host[str(sub)] = span.span_id
        stack.extend(span.children)

    def walk(span: Any, parent: str | None, run_key: str) -> None:
        if span.span_id in seen:
            return
        seen.add(span.span_id)
        out.append((span, parent, run_key))
        for child in span.children:
            walk(child, span.span_id, run_key)

    walk(root, None, main_key or "")
    # ② 子 run：根挂到委托它的 span 下（找不到归属就留在顶层，不丢）
    for key, sub_root in (roots or {}).items():
        if key in seen:
            continue
        walk(sub_root, host.get(key), key)
    return out


class TraceStore:
    """订阅 span 事件并落库。

    **写内存、批量落盘**：一个 run 可能几十个 span，每条都 `INSERT` + `commit`
    会把 event loop 拖慢（span 事件在热路径上）。`flush()` 在 `AGENT_END` 时调。
    """

    def __init__(self, database: Database | None) -> None:
        self._db = database
        self._finished: list[tuple[str, str, str, float, str, Any]] = []
        #: 已挂过的 bus —— `attach` 幂等，重连 / 多次 start 不会重复收。
        #: **用 `WeakSet` 不用 `id(bus)`**：`id()` 在对象被 GC 后会被新对象复用，
        #: 后来的 bus 会「撞上」旧 id 被误判成已挂 → **新会话的 trace 整个不工作**
        #: （实测：第一个 session 有 trace，后面的全没有）。
        self._attached: weakref.WeakSet[Any] = weakref.WeakSet()

    async def ensure_tables(self) -> None:
        if self._db is None:
            return
        await self._db.create_tables()
        await self._backfill_aggregates()

    async def _backfill_aggregates(self) -> None:
        """给老数据补算反规范化聚合（新列刚加时全是默认值）。

        幂等：每次启动都跑一遍，代价是「扫一遍 traces + 它们的 spans」——
        本地工具几十条 trace，忽略不计。顺带把 0 时长的老 trace 用 spans 的
        最晚结束时间重算 `duration_ms` / `ended_at`。
        """
        assert self._db is not None
        async with self._db.session() as session:
            rows = list((await session.execute(select(TraceRow))).scalars().all())
            for row in rows:
                spans = list(
                    (
                        await session.execute(
                            select(TraceSpanRow).where(TraceSpanRow.trace_id == row.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                agg_in = agg_out = agg_cache = agg_cost = 0.0
                agg_err = agg_warn = 0
                span_end_ms = 0.0
                for span in spans:
                    try:
                        attrs = json.loads(span.attrs_json or "{}")
                    except ValueError:
                        attrs = {}
                    agg_in += _num(attrs.get("input_tokens"))
                    agg_out += _num(attrs.get("output_tokens"))
                    agg_cache += _num(attrs.get("cache_read_tokens"))
                    agg_cost += _num(attrs.get("cost_usd"))
                    span_status = getattr(span, "status", "ok") or "ok"
                    if span_status == "error" or span.error:
                        agg_err += 1
                    elif span_status == "warn":
                        agg_warn += 1
                    if span.ended_at is not None:
                        span_end_ms = max(span_end_ms, (span.ended_at - row.started_at) * 1000)
                row.input_tokens = int(agg_in)
                row.output_tokens = int(agg_out)
                row.cache_read_tokens = int(agg_cache)
                row.cost_usd = agg_cost
                row.errors = agg_err
                row.warns = agg_warn
                row.status = (
                    "error"
                    if (agg_err or row.stop_reason == "error")
                    else "warn"
                    if agg_warn
                    else "ok"
                )
                if row.duration_ms <= 0:
                    # 旧 trace 的 `ended_at` 可能等于 `started_at`（root 时长没写上），
                    # 用 spans 的最晚结束时间重算。
                    if span_end_ms > 0:
                        row.duration_ms = span_end_ms
                        row.ended_at = row.started_at + span_end_ms / 1000.0
                    elif row.ended_at:
                        row.duration_ms = (row.ended_at - row.started_at) * 1000
            await session.commit()

    # ── 订阅 ──

    def attach(self, bus: EventBus, *, session_id: str, user_id: str = "local") -> None:
        """挂到某个 session 的常驻 bus 上（WS 连接 / run 启动前调用）。

        **事件 → span 的映射复用 SDK 的 `TraceRecorder`**：它已经知道
        `model_call` / `tool_execution_*` / `turn_*` 怎么配对成树。
        server 只负责「run 结束后把树落库」——不重新实现一套配对逻辑
        （那样 SDK 加一种事件，这里就漏一种）。
        """
        if bus in self._attached:
            return
        self._attached.add(bus)
        recorder = TraceRecorder(redact=True)
        holder: dict[str, Any] = {"trace_id": None, "started_at": None}

        def _on(event: Any, ctx: Any = None) -> None:
            # `trace_id` 在**第二个参数**里（`EventBus.dispatch` 的 handler 签名是
            # `(event, ctx)`，写成单参数会 TypeError —— 这个坑踩过）
            trace_id = getattr(ctx, "trace_id", None) if ctx is not None else None
            # **只在主 run 的 `agent_start` 时锁定 `trace_id`**。
            # `ctx.trace_id` 是 `HookContext` 的单值，每个 `agent_start` 都换新 ——
            # 子 run 的 `agent_start` 会把 holder 里的值覆盖成子的，于是父 run
            # 落库时用的 `TraceRow.id` 是子的 trace_id（实测）。
            is_main_start = (
                isinstance(event, AgentStartEvent)
                and getattr(event, "session_id", "") == session_id
            )
            if trace_id and (is_main_start or holder["trace_id"] is None):
                holder["trace_id"] = trace_id
            if isinstance(event, AgentStartEvent) and holder["started_at"] is None:
                holder["started_at"] = event.timestamp
            recorder.handle(event)
            if isinstance(event, AgentEndEvent):
                # **只有主 run 的 `agent_end` 才落库**。子 run（`as_tool`）也会发
                # `agent_end`，但它走的是同一个 bus；不拦的话：
                #   ① 子 run 结束时就把**还在跑的父 run** 存成半成品
                #      （树上还没 `investigate` / `agent:analyst`，只有子的
                #      `grep`/`read`）—— 看起来像「trace 里没有 subagent」；
                #   ② 同一个 trace 被写两次（子结束、父结束各一次）。
                # **空串也放行**（兼容没传 `session_id` 的调用方 / 旧路径）。
                # 只拦「明确是别的 session」的那种 —— 也就是子 run 的 `agent_end`。
                ended_sid = getattr(event, "session_id", "") or ""
                if ended_sid and ended_sid != session_id:
                    return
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
                # **必须清空**：`started_at` 只在为 None 时设，不清的话同一个
                # session 的第 2、3… 个 run 都会沿用第 1 个 run 的起始时间
                # （实测：4 个 run 的 started_at 全是同一秒）。
                holder["started_at"] = None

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
            # **`freeze_all()` 而不是 `span`**：子 run（`as_tool`）是独立的
            # `session_id`、独立的根。只要主 run 的树会让子 run 的 span 全丢
            # （它们不在主 root 的子节点里）——那正是「agent:analyst 下面空白」。
            roots = recorder.freeze_all()
            starts = recorder.run_starts()
            root = roots.get(session_id) or recorder.span
            if not tid or root is None:
                logger.warning("trace %s 没有根 span（agent_start 没到？），跳过", tid)
                continue
            try:
                await self._write(
                    tid, session_id, user_id, started_at, stop_reason, root, roots, starts
                )
                written += 1
            except Exception:  # noqa: BLE001 — 落库失败不该打断 WS
                logger.exception("trace 落库失败: %s", tid)
            finally:
                # **丢弃已落库的 run 状态**：recorder 是会话级常驻的，子 run 的
                # state 不随主 run 重置；不丢的话下一轮 `freeze_all()` 会把旧
                # span 再写一遍 → `trace_spans` 主键冲突 → 整条 trace 落库失败。
                recorder.forget(roots.keys())
        return written

    async def _write(
        self,
        trace_id: str,
        session_id: str,
        user_id: str,
        started_at: float,
        stop_reason: str,
        root: Any,
        roots: dict[str, Any] | None = None,
        starts: dict[str, float] | None = None,
    ) -> None:
        assert self._db is not None
        async with self._db.session() as session:
            # **兜底 `_duration`**：主 run 的 `agent_end` 如果丢了（异常路径 /
            # 被取消），`root.duration_ms` 是 0 —— 前端拿它当比例尺，`turn` 的
            # 10s 会被除成 100%（实测：run=0ms、turn 满宽、子 span 全挤左边）。
            # 用「子节点最晚结束时间」推一个总时长。
            root_duration = root.duration_ms or _span_span_ms(root)
            # **子 run 用自己的 `trace_start` 当基准**：`freeze_all()` 里每个
            # span 的 `start_ms` 是相对它那根 run 的 `agent_start`，主 run 的
            # `started_at` 只适用于主 run。子 run 的 span 若也拿 `started_at`
            # 当基准，会被平移到主 run 起点（实测：子 run 的 `run` span 落在
            # off=0，而它的父 `agent:*` 在 off≈8s，时间线关系错位）。
            flat = _flatten_entities(root, roots, main_key=session_id)
            # 顺手把聚合指标算好，反规范化到 `traces` 上（列表页免扫 spans）。
            agg_in = agg_out = agg_cache = agg_cost = 0.0
            agg_err = agg_warn = 0
            for span, _parent_id, _run_key in flat:
                attrs = span.attrs or {}
                agg_in += _num(attrs.get("input_tokens"))
                agg_out += _num(attrs.get("output_tokens"))
                agg_cache += _num(attrs.get("cache_read_tokens"))
                agg_cost += _num(attrs.get("cost_usd"))
                span_status = getattr(span, "status", "ok") or "ok"
                if span_status == "error":
                    agg_err += 1
                elif span_status == "warn":
                    agg_warn += 1
            agg_status = (
                "error" if (agg_err or stop_reason == "error") else "warn" if agg_warn else "ok"
            )

            existing = await session.get(TraceRow, trace_id)
            if existing is None:
                session.add(
                    TraceRow(
                        id=trace_id,
                        session_id=session_id,
                        user_id=user_id,
                        started_at=started_at,
                        ended_at=started_at + root_duration / 1000.0,
                        stop_reason=stop_reason,
                        duration_ms=root_duration,
                        input_tokens=int(agg_in),
                        output_tokens=int(agg_out),
                        cache_read_tokens=int(agg_cache),
                        cost_usd=agg_cost,
                        errors=agg_err,
                        warns=agg_warn,
                        status=agg_status,
                    )
                )
            else:
                existing.ended_at = started_at + root_duration / 1000.0
                existing.stop_reason = stop_reason
                existing.duration_ms = root_duration
                existing.input_tokens = int(agg_in)
                existing.output_tokens = int(agg_out)
                existing.cache_read_tokens = int(agg_cache)
                existing.cost_usd = agg_cost
                existing.errors = agg_err
                existing.warns = agg_warn
                existing.status = agg_status
            # 同一个 trace 重刷（重启续跑复用 trace_id）时先清 spans
            await session.execute(delete(TraceSpanRow).where(TraceSpanRow.trace_id == trace_id))
            for span, parent_id, run_key in flat:
                base = (starts or {}).get(run_key, started_at)
                session.add(
                    TraceSpanRow(
                        id=span.span_id,
                        trace_id=trace_id,
                        parent_id=parent_id,
                        kind=span.kind,
                        name=span.name,
                        started_at=base + span.start_ms / 1000.0,
                        ended_at=base + (span.start_ms + span.duration_ms) / 1000.0,
                        attrs_json=json.dumps(span.attrs, ensure_ascii=False, default=str),
                        status=span.status,
                        error=None,
                    )
                )
            await session.commit()

    # ── 查询 ──

    async def trace_of_session(self, session_id: str) -> dict[str, Any] | None:
        """给定一个 **run 的 session_id**（含 `as_tool` 子 run）→ 它所在的 trace。

        子 run **没有独立 trace 行**（整棵 run 树落成一条，子 run 以嵌套 `run`
        span 的形式在里面），所以委托 span 上的 `attrs.sub_session` 以前是个
        **死指针**。这里让它可解析：返回 `{trace_id, host_span_id, spans}`，
        `spans` 是该子 run 的 span 子树（= 委托 span 的孩子）。
        """
        if self._db is None:
            return None
        from sqlalchemy import text

        # PostgreSQL 用 jsonb 算子；sqlite（测试）没有 `->>`，回退到 LIKE
        # （`sub_session` 的值是 hex id，不会撞其他字段）。
        sql = (
            "SELECT trace_id, id FROM trace_spans "
            "WHERE attrs_json::jsonb->>'sub_session' = :sid LIMIT 1"
            if self._db.backend == "postgres"
            else "SELECT trace_id, id FROM trace_spans "
            "WHERE attrs_json LIKE '%\"sub_session\": \"%' || :sid || '\"%' LIMIT 1"
        )
        async with self._db.session() as s:
            row = (await s.execute(text(sql), {"sid": session_id})).first()
        if row is None or not row[0]:
            return None
        trace_id, host_span_id = str(row[0]), str(row[1])
        full = await self.get_trace(trace_id)
        if full is None:
            return None
        spans = full.get("spans") or []
        children: dict[str, list[dict[str, Any]]] = {}
        for span in spans:
            children.setdefault(str(span.get("parent_id") or ""), []).append(span)
        subtree: list[dict[str, Any]] = []
        stack = [host_span_id]
        while stack:
            parent = stack.pop()
            for child in children.get(parent, []):
                subtree.append(child)
                stack.append(str(child["id"]))
        return {
            "trace_id": trace_id,
            "session_id": session_id,
            "host_span_id": host_span_id,
            "spans": subtree,
        }

    async def list_traces(
        self,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
        since: float | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """按条件列 trace。

        聚合指标已反规范化到 `traces`（`flush()` 时算好），这里直接单表读——
        不用再拉全量 spans + 解析 JSON。`status` 也直接下推 SQL。
        """
        if self._db is None:
            return []
        async with self._db.session() as session:
            stmt = select(TraceRow).order_by(TraceRow.started_at.desc()).limit(limit).offset(offset)
            if session_id is not None:
                stmt = stmt.where(TraceRow.session_id == session_id)
            if user_id is not None:
                stmt = stmt.where(TraceRow.user_id == user_id)
            if since is not None:
                stmt = stmt.where(TraceRow.started_at >= since)
            if status in {"ok", "error"}:
                stmt = stmt.where(TraceRow.status == status)
            rows = list((await session.execute(stmt)).scalars().all())

        out: list[dict[str, Any]] = []
        for row in rows:
            duration_ms = row.duration_ms or (
                (row.ended_at - row.started_at) * 1000 if row.ended_at else None
            )
            out.append(
                {
                    "id": row.id,
                    "session_id": row.session_id,
                    "user_id": row.user_id,
                    "started_at": row.started_at,
                    "ended_at": row.ended_at,
                    "stop_reason": row.stop_reason,
                    "duration_ms": duration_ms,
                    "input_tokens": int(row.input_tokens),
                    "output_tokens": int(row.output_tokens),
                    "cost_usd": row.cost_usd or None,
                    "errors": int(row.errors),
                    "warns": int(row.warns),
                    "status": row.status,
                }
            )
        return out

    async def stats(
        self,
        *,
        since: float | None = None,
        user_id: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """聚合指标（p50 / p95 / 错误率 / token / 成本）。"""
        items = await self.list_traces(
            since=since, user_id=user_id, session_id=session_id, limit=2000
        )
        durations = sorted(item["duration_ms"] for item in items if item["duration_ms"] is not None)
        errors = sum(1 for item in items if item["status"] == "error")
        return {
            "runs": len(items),
            "p50_ms": _percentile(durations, 0.50),
            "p95_ms": _percentile(durations, 0.95),
            "error_rate": (errors / len(items)) if items else 0.0,
            "input_tokens": sum(item["input_tokens"] for item in items),
            "output_tokens": sum(item["output_tokens"] for item in items),
            "cost_usd": sum(item["cost_usd"] or 0.0 for item in items),
            "warns": sum(item["warns"] for item in items),
        }

    async def facets(self, *, since: float | None = None) -> dict[str, Any]:
        """筛选面板要的「每个选项命中多少条」。

        和 Langfuse 一样给**计数**：不给的话用户不知道筛完还剩几条，只能瞎点。
        """
        items = await self.list_traces(since=since, limit=2000)
        users: dict[str, int] = {}
        status: dict[str, int] = {}
        kinds: dict[str, int] = {}
        for item in items:
            users[item["user_id"]] = users.get(item["user_id"], 0) + 1
            status[item["status"]] = status.get(item["status"], 0) + 1
            kinds[item.get("kind", "run")] = kinds.get(item.get("kind", "run"), 0) + 1
        return {"users": users, "status": status, "kinds": kinds, "total": len(items)}

    async def histogram(
        self, *, since: float | None = None, buckets: int = 24
    ) -> list[dict[str, Any]]:
        """按时间分桶的 run 数（中栏顶部那排柱子）。"""
        items = await self.list_traces(since=since, limit=2000)
        if not items:
            return []
        now = time.time()
        start = since if since is not None else min(item["started_at"] for item in items)
        width = max((now - start) / buckets, 1.0)
        out = [{"start": start + index * width, "count": 0} for index in range(buckets)]
        for item in items:
            index = int((item["started_at"] - start) / width)
            index = min(max(index, 0), buckets - 1)
            out[index]["count"] += 1
        return out

    async def list_users(self) -> list[str]:
        """筛选下拉：出现过 trace 的用户。"""
        if self._db is None:
            return []
        async with self._db.session() as session:
            rows = (await session.execute(select(TraceRow.user_id).distinct())).scalars().all()
        return sorted({row for row in rows if row})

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
            # 反规范化聚合（`TraceDetailOut` 继承 `TraceOut`，schema 里就有这些字段）
            "duration_ms": trace.duration_ms
            or ((trace.ended_at - trace.started_at) * 1000 if trace.ended_at else None),
            "input_tokens": int(trace.input_tokens),
            "output_tokens": int(trace.output_tokens),
            "cost_usd": trace.cost_usd or None,
            "errors": int(trace.errors),
            "warns": int(trace.warns),
            "status": trace.status,
            "spans": [
                {
                    # **两个都要去掉 `{trace_id}:` 前缀**：落库时 span id 是
                    # `{trace_id}:{path}`，`parent_id` 也是同样格式。只剥 id 不剥
                    # parent_id → 前端拿 `run` 和 `{trace_id}:run` 比，永远不相等
                    # → 全部节点当顶层渲染（实测：153 个 span 全平铺，看不出层级）。
                    "id": row.id.split(":", 1)[-1],
                    "parent_id": (row.parent_id.split(":", 1)[-1] if row.parent_id else None),
                    "kind": row.kind,
                    "name": row.name,
                    "started_at": row.started_at,
                    "ended_at": row.ended_at,
                    "attrs": json.loads(row.attrs_json or "{}"),
                    "status": getattr(row, "status", "ok") or "ok",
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
