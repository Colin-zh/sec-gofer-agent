"""调用链追踪。

事件消费者：把成对事件（start/end）翻译成 span 树，回答「这一次 run 的时间去哪了」。

    recorder = TraceRecorder()
    attach(bus, tracing=recorder)
    await run(..., bus=bus)
    print(recorder.render_tree())

与 metrics 的分工：metrics 看聚合分布，tracing 看单次时序。
不侵入 runner，也不新增打点（数据全来自已有事件）。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Generator, Iterable
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sec.runtime.hooks import Event, EventBus, current_tool
from sec.utils.id import new_span_id
from sec.utils.redact import redact_mapping

#: 当前 task 里嵌套的自定义 span 栈（`span()` 进入时 push、退出时 pop）。
#: `TraceRecorder._add` 用它把「自定义 span 内部发生的 llm / retrieve」挂到最
#: 内层自定义 span 下，而不是回落到 turn/run —— 否则 maintenance 阶段的
#: `procedural.extract` 会变成 `maintenance · procedural` 的兄弟节点（实测）。
_CUSTOM_STACK: ContextVar[tuple[str, ...]] = ContextVar("sec_custom_spans", default=())


@dataclass(frozen=True, slots=True)
class Span:
    """一个时间区间（trace 树节点）。"""

    name: str
    kind: str  # run / turn / llm / tool / retrieve / custom
    start_ms: float  # 相对 trace 起点的偏移
    duration_ms: float
    status: str = "ok"  # ok / error
    attrs: dict[str, Any] = field(default_factory=dict)
    children: tuple[Span, ...] = ()
    #: **每个 span 的真实身份**。以前没有它，落库时用 `{trace_id}:{path}` 拼
    #: 主键 —— 两个并行的子 run 路径完全一样（都是 `run` / `run/turn-1`），
    #: 于是**后写的覆盖先写的**（实测丢了一半 span）。
    span_id: str = ""
    #: 父 span 的 `span_id`（顶层为 `None`）。之前也靠路径推，同样会撞。
    parent_id: str | None = None


@dataclass
class _RunState:
    """**一次 run** 的观测状态。

    key 是事件的 `session_id` —— 子 run（`as_tool`）在**独立 session** 里跑，
    所以天然隔离。这些字段以前是 `TraceRecorder` 的实例变量（单值），
    两个子 run 并行时 `turn_start` 互相覆盖 → **A 的 tool span 挂到 B 的 turn
    下面**（实测：`agent:analyst` 的 14s 下面空的，子 run 的 span 全错位）。

    `_closed` 曾经写在 recorder 上，注释里那句「上一轮 run 已经 agent_end 但
    还没收到新的 agent_start」说的就是**同一个 session 的连续两轮**，所以它
    也该按 run 隔离。
    """

    trace_start: float | None = None
    root: _Builder | None = None
    turn: _Builder | None = None
    last_llm: _Builder | None = None
    closed: bool = False
    early_guardrails: list[Any] = field(default_factory=list)
    tools: dict[str, _Builder] = field(default_factory=dict)
    retrieves: dict[str, _Builder] = field(default_factory=dict)
    custom: dict[str, _Builder] = field(default_factory=dict)


@dataclass
class _Builder:
    """可变构建器（span 结束前还在收子节点）。"""

    name: str
    kind: str
    start: float  # time.time()
    status: str = "ok"
    attrs: dict[str, Any] = field(default_factory=dict)
    children: list[_Builder] = field(default_factory=list)
    span_id: str = field(default_factory=new_span_id)

    def freeze(self, trace_start: float, parent_id: str | None = None) -> Span:
        return Span(
            name=self.name,
            kind=self.kind,
            start_ms=(self.start - trace_start) * 1000,
            duration_ms=self.attrs.get("_duration", 0.0) * 1000,
            status=self.status,
            attrs={k: v for k, v in self.attrs.items() if not k.startswith("_")},
            children=tuple(child.freeze(trace_start, self.span_id) for child in self.children),
            span_id=self.span_id,
            parent_id=parent_id,
        )


class TraceRecorder:
    """事件对配对器：start/end 事件 → span 树（单 recorder 对应一次 run）。

    默认**不脱敏、不截断**：tracing 的用途是复现问题，脱敏会破坏复现能力。
    trace 数据默认只在内存（`render_tree()` 打印），不落盘。

    - `capture_args=False`：不记录工具入参（敏感场景）
    - `redact=True`：对入参做脱敏（需要把 trace 外传/落盘时）
    - `max_arg_chars=N`：截断超长入参（默认不截断）
    """

    def __init__(
        self,
        *,
        capture_args: bool = True,
        redact: bool = False,
        max_arg_chars: int | None = None,
    ) -> None:
        self._capture_args = capture_args
        self._redact = redact
        self._max_arg_chars = max_arg_chars
        #: `session_id → 该 run 的状态`。**主 run 只有一个，但子 run 会有多个**
        #: （`as_tool` 每个子 agent 一条独立 session），并行时它们的
        #: `turn_start` / `model_call` 会交错到达同一个 recorder。
        self._runs: dict[str, _RunState] = {}

    # ---- 读取 ----

    def _state(self, event: Any) -> _RunState:
        key = getattr(event, "session_id", "") or ""
        # **只有 `agent_start` / `agent_end` 带 `session_id`**（其余事件——`turn_*`
        # / `tool_*` / `retrieve_*` / `guardrail_triggered` / `span_*`——工厂都不传）。
        # 不兜底的话它们全落进 `""` 这个空 state，`root is None` 直接被丢弃
        # （实测：guardrail / tool / retrieve 全丢，只剩 run/turn/chat）。
        if not key:
            main = self._main_state()
            if main is not None:
                return main
        state = self._runs.get(key)
        if state is None:
            state = _RunState()
            self._runs[key] = state
        return state

    @property
    def span(self) -> Span | None:
        """**主 run** 的根 span（最近一个 `agent_start` 的那个 session）。"""
        main = self._main_state()
        if main is None or main.root is None or main.trace_start is None:
            return None
        return main.root.freeze(main.trace_start)

    def freeze_all(self) -> dict[str, Span]:
        """`session_id → 该 run 的根 span`（**含子 run**）。

        `trace_store` 落库时用它：主 run 落成一条 trace，子 run 的根挂到
        带 `sub_session` 的 `agent:*` span 下 —— 这样一张图能看全。
        """
        out: dict[str, Span] = {}
        for key, state in self._runs.items():
            if state.root is None or state.trace_start is None:
                continue
            out[key] = state.root.freeze(state.trace_start)
        return out

    def run_starts(self) -> dict[str, float]:
        """`session_id → 该 run 的 `trace_start`（主 run + 子 run）。

        `freeze_all()` 里每个 `Span.start_ms` 都是相对**它自己那根 run** 的
        `trace_start`（子 run 的 `agent_start` 时间）。落库转绝对时间时必须按
        span 所属的 run 取各自基准——不能全用主 run 的 `started_at`，否则子 run
        的 span 全被平移到主 run 起点，时间线关系错位（实测）。
        """
        return {
            key: state.trace_start
            for key, state in self._runs.items()
            if state.trace_start is not None
        }

    def forget(self, session_ids: Iterable[str]) -> None:
        """丢弃这些 run 的观测状态（**落库后调用**）。

        为什么必须丢弃：recorder 挂在**会话级常驻 bus** 上（`runs.bus_for` 按
        session 缓存），而 `as_tool` 子 run 是独立 `session_id` 的 state，
        **不会随主 run 的 `agent_start` 重置**。不清掉的话：

        - 下一轮 `freeze_all()` 会把**上一轮已落库的子 run** 再交出去；
        - `trace_spans` 主键就是 `span_id`，重复 INSERT → `UniqueViolationError`；
        - `_write` 是一个事务，于是**整条新 trace 也跟着回滚**（实测：只有第一条
          trace 落库，后续 run 全部消失）。
        """
        for session_id in session_ids:
            self._runs.pop(session_id, None)

    def _main_state(self) -> _RunState | None:
        """最早 `agent_start` 的那个 run（= 父 run，子 run 都是它派生出来的）。"""
        for state in self._runs.values():
            if state.root is not None:
                return state
        return None

    def render_tree(self) -> str:
        root = self.span
        if root is None:
            return "(no trace)"
        lines = [f"trace ({root.duration_ms:.0f}ms)"]
        _render(root, lines, prefix="", is_last=True)
        return "\n".join(lines)

    # ---- 事件处理 ----

    def handle(self, event: Any) -> None:
        """把事件翻译成 span。**按 `session_id` 分 run**（并行子 run 不互相踩）。"""
        kind = event.type
        st = self._state(event)

        if kind == "guardrail_triggered" and (st.root is None or st.closed):
            # **`input` 护栏在 `agent_start` 之前触发**（进入 agent 前就过滤用户输入），
            # 此时还没有 run span 可挂。先暂存，`agent_start` 时补进来 —— 丢掉的话
            # 「这条输入被谁改过」在 trace 里就永远查不到。
            st.early_guardrails.append(event)
            return
        if kind == "agent_start":
            st.trace_start = event.timestamp
            st.closed = False
            st.last_llm = None
            st.turn = None
            root_attrs: dict[str, Any] = {}
            system_prompt = getattr(event, "system_prompt", "") or ""
            task = getattr(event, "task", "") or ""
            # system prompt 可能几千字，截断到 4000（够看，不至于把 trace 撑爆）
            if system_prompt:
                root_attrs["system"] = system_prompt[:4000]
            if task:
                root_attrs["input"] = task
            st.root = _Builder(name="run", kind="run", start=event.timestamp, attrs=root_attrs)
            early, st.early_guardrails = st.early_guardrails, []
            for pending in early:
                self.handle(pending)
            return
        if kind == "agent_end":
            # 不在这里清 `root`：`TraceStore` 落库时还要读 `recorder.span`。
            # 用 `closed` 表示「这一轮结束了」，让下一轮的 early 事件走暂存。
            st.closed = True
            self._close_turn(st, event.timestamp)
            if st.root is not None:
                st.root.attrs["_duration"] = event.timestamp - st.root.start
                output = getattr(event, "output", "") or ""
                if output:
                    st.root.attrs["output"] = output
            return
        if st.root is None:
            return

        if kind == "guardrail_triggered":
            # 瞬时 span（start == end）：护栏是同步判定，没有「持续时长」。
            # 挂到当前 turn 下，时间轴上能看到「这一轮被谁改了」。
            self._add(
                st,
                _Builder(
                    name=f"{event.validator} · {event.action}",
                    kind="guardrail",
                    start=event.timestamp,
                    status="warn" if event.action in {"fix", "reject", "refrain"} else "ok",
                    attrs={
                        "validator": event.validator,
                        "on": event.on,
                        "action": event.action,
                        "reason": event.reason,
                        "changed": event.changed,
                    },
                ),
            )
            return

        if kind == "turn_start":
            self._close_turn(st, event.timestamp)
            st.turn = _Builder(name=f"turn #{event.turn}", kind="turn", start=event.timestamp)
            # 本轮用户输入（初始 task / follow-up）：写进 turn span，trace 里才
            # 能找到 follow-up 的落点（之前只有根 run 有 input，实测）。
            if getattr(event, "input", ""):
                st.turn.attrs["input"] = event.input
            # 当前 agent 名：handoff 后换人，turn span 要能看出这段是谁在跑
            if getattr(event, "agent", ""):
                st.turn.attrs["agent"] = event.agent
            st.root.children.append(st.turn)
        elif kind == "turn_steering":
            # turn 中途的 steer 输入：追加到当前 turn 的 `steering` 列表。
            if st.turn is not None:
                st.turn.attrs.setdefault("steering", []).append(event.text)
        elif kind == "turn_end":
            self._close_turn(st, event.timestamp, stop_reason=event.stop_reason)
        elif kind == "model_call":
            builder = _Builder(
                name=f"{event.kind} ({event.model})",
                kind="llm",
                start=event.timestamp - (event.latency_ms or 0) / 1000,
                attrs={
                    "_duration": (event.latency_ms or 0) / 1000,
                    "call": event.kind,
                    "provider": event.provider,
                    "input_tokens": _usage_field(event.usage, "input_tokens"),
                    "output_tokens": _usage_field(event.usage, "output_tokens"),
                    # 命中缓存的部分单独记：省的钱和「为什么这次便宜」都靠它
                    "cache_read_tokens": _usage_field(event.usage, "cache_read_tokens"),
                    "cache_write_tokens": _usage_field(event.usage, "cache_write_tokens"),
                    # 成本要单独记：`Usage` 里有但只算 tokens 的话 trace 页
                    # 没法聚合花费（provider 定价不同，不能从 tokens 反推）
                    "cost_usd": _usage_field(event.usage, "cost_usd"),
                    "attempts": _usage_field(event.usage, "attempts"),
                    **(
                        {"input": event.input, "output": event.output}
                        if getattr(event, "input", "") or getattr(event, "output", "")
                        else {}
                    ),
                    # 思维链单独落一个键：轨迹类指标（PlanAdherence）抽「agent 的计划」
                    # 只能从这儿拿——`output` 只有正文，出站消息还会跳过 thinking 块。
                    # 来源：`ModelCallRecord.reasoning`（provider 从 assistant 的
                    # `ThinkingContent` 块提取），两个 provider 都会填。
                    **({"reasoning": event.reasoning} if getattr(event, "reasoning", "") else {}),
                },
            )
            st.last_llm = builder
            self._add(st, builder)
        elif kind == "message_end":
            # **TTFT / 首正文 token 只在这条事件里**：`model_call` 拿到时流已经结束了，
            # 不知道首 token 什么时候到的。之前没人消费 → trace 页一直看不到。
            if st.last_llm is not None:
                if getattr(event, "ttft_ms", None) is not None:
                    st.last_llm.attrs["ttft_ms"] = round(event.ttft_ms, 1)
                if getattr(event, "ttfr_ms", None) is not None:
                    st.last_llm.attrs["ttfr_ms"] = round(event.ttfr_ms, 1)
        elif kind == "tool_execution_start":
            builder = _Builder(name=event.name, kind="tool", start=event.timestamp)
            if self._capture_args and event.arguments:
                builder.attrs["args"] = _prepare_args(
                    event.arguments, redact=self._redact, max_chars=self._max_arg_chars
                )
            # **开始时就把父定下来**：结束时（`tool_execution_end`）`turn` 可能已经
            # 被 `turn_end` 清空（`max_steps` 时 turn 先结束、工具后收尾），
            # 那时再挂父就回落到 `root` → 工具和它所属的 turn 变成兄弟（实测）。
            # 工具内的 llm span 需要它先在树里，所以这里挂也不影响嵌套。
            self._add(st, builder)
            st.tools[event.tool_use_id] = builder
        elif kind == "tool_execution_end":
            builder = st.tools.pop(event.tool_use_id, None)
            if builder is not None:
                builder.attrs["_duration"] = event.timestamp - builder.start
                builder.status = "error" if event.is_error else "ok"
                preview = getattr(event, "result_preview", "")
                if preview:
                    builder.attrs["result"] = preview
                # 不在这里 `_add`：父在 `tool_execution_start` 时就定了
        elif kind == "retrieve_started":
            retrieve_attrs: dict[str, Any] = {}
            q = getattr(event, "query", "") or ""
            if q:
                retrieve_attrs["query"] = q
            src = getattr(event, "source", "")
            if src:
                retrieve_attrs["source"] = src
            st.retrieves[event.query_hash] = _Builder(
                name=f"retrieve {event.source}",
                kind="retrieve",
                start=event.timestamp,
                attrs=retrieve_attrs,
            )
        elif kind == "retrieve_completed":
            builder = st.retrieves.pop(getattr(event, "query_hash", ""), None)
            if builder is None:
                builder = _Builder(
                    name=f"retrieve {event.source}",
                    kind="retrieve",
                    start=event.timestamp - event.latency,
                )
            builder.attrs["_duration"] = event.latency
            builder.attrs["results"] = event.result_count
            # **结构化命中**：id / 来源 / 定位 / 分数（前端表格用它，
            # `hit_docs` 只有截断正文，看不出「这段来自哪篇文档」）
            structured = list(getattr(event, "hits", ()) or ())[:10]
            if structured:
                builder.attrs["hits"] = [
                    {
                        "id": h.id,
                        "source": h.source,
                        "source_kind": h.source_kind,
                        "locator": h.locator,
                        "score": round(h.score, 4),
                        "preview": h.content[:120],
                    }
                    for h in structured
                ]
            if event.scores:
                builder.attrs["top_score"] = round(max(event.scores), 4)
            # **命中明细**：前端要列成表格（「检索到了哪几条」比「5 条」有用得多）
            ids = list(getattr(event, "result_ids", ()) or ())[:10]
            docs = list(getattr(event, "documents", ()) or ())[:10]
            scores = list(getattr(event, "scores", ()) or ())[:10]
            if ids:
                builder.attrs["hit_ids"] = ids
            if docs:
                builder.attrs["hit_docs"] = [d[:200] for d in docs]
            if scores:
                builder.attrs["hit_scores"] = [round(s, 4) for s in scores]
            builder.status = event.status
            self._add(st, builder)
        elif kind == "session_after_compact":
            builder = _Builder(
                name="compact",
                kind="compact",
                start=event.timestamp,
                attrs={
                    "tokens_before": event.tokens_before,
                    "tokens_after": event.tokens_after,
                    "saved": event.tokens_before - event.tokens_after,
                },
            )
            self._add(st, builder)
        elif kind == "span_start":
            builder = _Builder(
                name=event.name,
                kind=getattr(event, "kind", "custom") or "custom",
                start=event.timestamp,
                attrs=dict(event.attrs),
            )
            st.custom[event.span_id] = builder
            if event.parent_id is not None:
                parent = st.custom.get(event.parent_id) or st.tools.get(event.parent_id)
            else:
                parent = st.turn or st.root
            if parent is not None:
                parent.children.append(builder)
        elif kind == "span_end":
            builder = st.custom.pop(event.span_id, None)
            if builder is not None:
                builder.attrs["_duration"] = event.timestamp - builder.start
                builder.status = "error" if event.is_error else "ok"
                # **退出时才补的 attrs**（`async with span(...) as sp: sp.attrs[...]`）
                # `span_start` 时只能拿到入参，`git.revision` / `git.receipt` 这种
                # 「返回值才有信息」的步骤全靠这里。
                late = getattr(event, "attrs", None)
                if late:
                    builder.attrs.update(late)

    # ---- 内部 ----

    def _close_turn(self, st: _RunState, timestamp: float, stop_reason: str | None = None) -> None:
        if st.turn is None:
            return
        st.turn.attrs["_duration"] = timestamp - st.turn.start
        if stop_reason is not None:
            st.turn.attrs["stop_reason"] = stop_reason
        st.turn = None

    def _add(self, st: _RunState, builder: _Builder) -> None:
        """挂到当前自定义 span > 当前工具 > 当前 turn > 根。"""
        # `current_tool()` 是 contextvar → 每个 task 独立，并行子 run 不会串
        tool_id = current_tool()
        # 自定义 span（`span()`）内部发生的 llm / retrieve 应挂到最内层自定义
        # span 下，而不是回落到 turn/run（maintenance 阶段的 `procedural.extract`
        # 就是靠这个挂到 `maintenance · procedural` 下，实测）。
        custom_ids = _CUSTOM_STACK.get()
        custom = st.custom.get(custom_ids[-1]) if custom_ids else None
        parent = (
            custom or (st.tools.get(tool_id) if tool_id is not None else None) or st.turn or st.root
        )
        if parent is not None:
            parent.children.append(builder)


def _prepare_args(
    arguments: dict[str, Any], *, redact: bool, max_chars: int | None
) -> dict[str, Any]:
    """工具入参 → span attrs。

    默认原样保留（复现问题优先）；`redact=True` 时脱敏，`max_chars` 时截断。
    """
    data: Any = redact_mapping(arguments) if redact else arguments
    if max_chars is None:
        return dict(data)
    text = json.dumps(data, ensure_ascii=False, default=str)
    if len(text) <= max_chars:
        return dict(data)
    return {"_truncated": text[: max_chars - 3] + "...", "_chars": len(text)}


def _usage_field(usage: Any, name: str) -> Any:
    return None if usage is None else getattr(usage, name, None)


def _fmt_attrs(attrs: dict[str, Any], limit: int = 60) -> str:
    """把 custom span 的 attrs 压成一行 `k=v k2=v2`。

    只渲染标量：dict / list / 自定义对象压不成一行，强行 `str()` 会产生
    跨行噪音并挤爆树状对齐；想看它们用 `recorder.span` 读原始 attrs。
    """
    parts: list[str] = []
    for key, value in attrs.items():
        if isinstance(value, bool) or value is None:
            parts.append(f"{key}={value}")
        elif isinstance(value, (str, int, float)):
            parts.append(f"{key}={str(value).replace(chr(10), ' ')}")
    text = " ".join(parts)
    return text[:limit] + "..." if len(text) > limit else text


def _render(span: Span, lines: list[str], prefix: str, is_last: bool) -> None:
    connector = "└── " if is_last else "├── "
    label = span.name
    detail = f"{span.duration_ms:.0f}ms"
    if span.kind == "llm":
        tokens = f"in={span.attrs.get('input_tokens')} out={span.attrs.get('output_tokens')}"
        attempts = span.attrs.get("attempts")
        if attempts and attempts > 1:
            tokens += f"  attempts={attempts}"  # 只在重试时显示
        detail += f"  {tokens}"
    elif span.kind == "tool":
        args = span.attrs.get("args")
        if args:
            text = json.dumps(args, ensure_ascii=False, default=str)
            label += f"({text[:80] + '...' if len(text) > 80 else text})"
        detail += f"  {span.status}"
        result = span.attrs.get("result")
        if result:
            text = str(result).replace("\n", " ")[:60]
            detail += f": {text}"
    elif span.kind == "retrieve":
        detail += f"  {span.attrs.get('results')} hits"
        if "top_score" in span.attrs:
            detail += f"  top={span.attrs['top_score']}"
        detail += f"  {span.status}"
    elif span.kind == "compact":
        detail = f"{span.attrs.get('tokens_before')} → {span.attrs.get('tokens_after')} tokens"
    elif span.kind == "turn":
        detail += f"  stop={span.attrs.get('stop_reason', '-')}"
    elif span.kind == "custom":
        # 用户自己打的 span：attrs 是**任意 kwarg**，只渲染标量（对象无法压缩成一行）
        rendered = _fmt_attrs(span.attrs)
        if rendered:
            detail += f"  {rendered}"
    lines.append(f"{prefix}{connector}{label}  {detail}")
    child_prefix = prefix + ("    " if is_last else "│   ")
    for index, child in enumerate(span.children):
        _render(child, lines, child_prefix, index == len(span.children) - 1)


def _attach_tracing(bus: EventBus, recorder: TraceRecorder) -> None:
    """订阅 tracing 相关事件（同步消费，保持事件顺序）。"""

    async def on_event(event: Any, context: Any) -> None:
        recorder.handle(event)

    for name in (
        Event.AGENT_START,
        Event.AGENT_END,
        Event.TURN_START,
        Event.TURN_STEERING,
        Event.TURN_END,
        Event.MODEL_CALL,
        Event.TOOL_EXECUTION_START,
        Event.TOOL_EXECUTION_END,
        Event.RETRIEVE_STARTED,
        Event.RETRIEVE_COMPLETED,
        Event.GUARDRAIL_TRIGGERED,
        Event.SPAN_START,
        Event.SPAN_END,
        Event.SESSION_AFTER_COMPACT,
    ):
        bus.on(name, on_event)


# ---------------------------------------------------------------------------
# 用户自定义 span：显式 bus 或当前 run 的 bus（contextvar）
# ---------------------------------------------------------------------------

_CURRENT_BUS: ContextVar[EventBus | None] = ContextVar("sec_current_bus", default=None)
_CURRENT_LOOP: ContextVar[Any] = ContextVar("sec_current_loop", default=None)


@contextmanager
def bind_bus(bus: EventBus) -> Generator[None, None, None]:
    """把 bus 绑定到当前协程上下文（runner 在 run 内调用）。

    之后业务代码（含工具内部）可直接用 `async with span("name")`，
    无需显式传 bus。
    """
    token = _CURRENT_BUS.set(bus)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # 子进程等无事件循环环境
        loop = None
    token_loop = _CURRENT_LOOP.set(loop)
    try:
        yield
    finally:
        _CURRENT_LOOP.reset(token_loop)
        _CURRENT_BUS.reset(token)


def current_bus() -> EventBus | None:
    """当前 run 的 bus（不在 run 内时为 None）。"""
    return _CURRENT_BUS.get()


class _Span:
    """span 上下文管理器：同时支持 `with`（同步工具）和 `async with`（异步工具）。

    同步路径通过 `run_coroutine_threadsafe` 把 dispatch 投递回主事件循环
    （`bind_bus` 时保存），因此同步工具无需 `await` 也能打点。
    """

    def __init__(
        self, name: str, bus: EventBus | None, attrs: dict[str, Any], *, kind: str = "custom"
    ) -> None:
        self._name = name
        self._explicit_bus = bus
        self._attrs = attrs
        self._kind = kind
        self._bus: EventBus | None = None
        self._loop: Any = None
        self._span_id: str | None = None
        self._stack_token: Any = None

    # ---- 公共 ----

    def _begin(self) -> str | None:
        bus = self._explicit_bus or _CURRENT_BUS.get()
        if bus is None:
            return None
        self._bus = bus
        stack = _CUSTOM_STACK.get()
        parent = stack[-1] if stack else current_tool()
        span_id = new_span_id()
        self._stack_token = _CUSTOM_STACK.set((*stack, span_id))
        self._span_id = span_id
        self._event = Event.span_start(
            span_id=span_id,
            name=self._name,
            kind=self._kind,
            parent_id=parent,
            **redact_mapping(self._attrs),
        )
        return span_id

    def _finish(self, is_error: bool) -> Any:
        assert self._span_id is not None
        # 带上退出时的最终 attrs（`as sp: sp.attrs[...] = ...` 的修改）
        late = {k: v for k, v in self._attrs.items()}
        return Event.span_end(span_id=self._span_id, is_error=is_error, attrs=late)

    def _close(self) -> None:
        if self._stack_token is not None:
            _CUSTOM_STACK.reset(self._stack_token)
            self._stack_token = None

    # ---- 同步：with ----

    @property
    def attrs(self) -> dict[str, Any]:
        """进入后可以往里写 —— 退出时才一起上报（`SpanEndEvent.attrs`）。"""
        return self._attrs

    def __enter__(self) -> _Span:
        span_id = self._begin()
        if span_id is None:
            return self
        self._loop = _CURRENT_LOOP.get()
        _dispatch_sync(self._loop, self._bus, self._event)
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._span_id is not None and self._bus is not None:
            _dispatch_sync(self._loop, self._bus, self._finish(exc is not None))
        self._close()

    # ---- 异步：async with ----

    async def __aenter__(self) -> _Span:
        span_id = self._begin()
        if span_id is None:
            return self
        await self._bus.dispatch(self._event)  # type: ignore[union-attr]
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._span_id is not None and self._bus is not None:
            await self._bus.dispatch(self._finish(exc is not None))
        self._close()


def span(
    name: str,
    *,
    kind: str = "custom",
    bus: EventBus | None = None,
    **attrs: Any,
) -> _Span:
    """给业务代码打点（显式 bus 或当前 run 的 bus）。

        # 同步工具（**attrs 是任意 kwarg，惯例是「复现这一步所需的最小信息」）
        with span("read_source", target=path):
            ...

        # 异步工具
        async with span("http_get", url=url, status=status):
            ...

    `kind` 决定 trace 页上的分类颜色：`custom` 是默认（用户业务打点），
    SDK 内部的维护步骤用 `maintenance`，避免全堆在 custom 里。

    无 bus 且不在 run 内时静默 no-op（yield None），不抛异常也不打点。
    """
    return _Span(name, bus, attrs, kind=kind)


@asynccontextmanager
async def trace_session(
    bus: EventBus,
    *,
    recorder: TraceRecorder | None = None,
    task: str = "",
    system_prompt: str = "",
) -> AsyncIterator[TraceRecorder]:
    """开一段**被观测的执行**——给**不是 sec.Agent** 的外部系统用。

    为什么需要它：`span()` 要挂在 root 下，而 root 只由 `agent_start` 创建。
    外部 agent 不跑 sec 的 runtime，就没有 `agent_start`，`span()` 会被静默丢弃
    （`_add()` 里 `parent is None`）。本函数发的就是那条 `agent_start`。

        async with trace_session(bus) as rec:
            async with span("my-agent", kind="agent", bus=bus):
                ...
        case = LLMTestCase(..., trace=rec.span)

    **为什么不让 `span()` 自建 root**：`span_*` 事件不带 `session_id`，
    自建的 root 会落进 key 为 `""` 的 state，`freeze_all()` 会把它当成一条
    独立的 trace 落库（session_id 为空），污染 trace 历史。

    Yields:
        挂在 `bus` 上的 `TraceRecorder`；`recorder.span` 就是这段执行的根 span。
    """
    from sec.runtime.hooks import bind_run_session

    rec = recorder or TraceRecorder(redact=True)
    if getattr(bus, "tracing", None) is None:
        from sec.observability.attach import attach

        attach(bus, tracing=rec, metrics=None, otel=False)

    session_id = f"trace-{new_span_id()}"
    with bind_run_session(session_id):
        await bus.dispatch(Event.agent_start(system_prompt=system_prompt, task=task))
        try:
            yield rec
        finally:
            await bus.dispatch(
                Event.agent_end(stop_reason="stop", output="", session_id=session_id)
            )


def _dispatch_sync(loop: Any, bus: EventBus | None, event: Any) -> None:
    """在同步上下文里把事件投递回主事件循环；无循环时用 bus.emit 降级。"""
    if bus is None:
        return
    if loop is None or loop.is_closed():
        emit = getattr(bus, "emit", None)
        if emit is not None:
            emit(event)
        return
    try:
        future = asyncio.run_coroutine_threadsafe(bus.dispatch(event), loop)
        future.result(timeout=5)
    except Exception:  # noqa: BLE001 — 观测失败不影响工具
        from sec.utils.logging import get_logger

        get_logger(__name__).debug("sync span dispatch failed", exc_info=True)
