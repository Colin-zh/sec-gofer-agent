"""调用链追踪。

事件消费者：把成对事件（start/end）翻译成 span 树，回答「这一次 run 的时间去哪了」。

    recorder = TraceRecorder()
    attach_tracing(bus, recorder)
    await run(..., bus=bus)
    print(recorder.render_tree())

与 metrics 的分工：metrics 看聚合分布，tracing 看单次时序。
不侵入 runner，也不新增打点（数据全来自已有事件）。
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sec.agent.hooks import Event, EventBus, current_tool
from sec.utils.id import new_span_id
from sec.utils.redact import redact_mapping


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


@dataclass
class _Builder:
    """可变构建器（span 结束前还在收子节点）。"""

    name: str
    kind: str
    start: float  # time.time()
    status: str = "ok"
    attrs: dict[str, Any] = field(default_factory=dict)
    children: list[_Builder] = field(default_factory=list)

    def freeze(self, trace_start: float) -> Span:
        return Span(
            name=self.name,
            kind=self.kind,
            start_ms=(self.start - trace_start) * 1000,
            duration_ms=self.attrs.get("_duration", 0.0) * 1000,
            status=self.status,
            attrs={k: v for k, v in self.attrs.items() if not k.startswith("_")},
            children=tuple(child.freeze(trace_start) for child in self.children),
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
        self._trace_start: float | None = None
        self._root: _Builder | None = None
        self._turn: _Builder | None = None
        self._tools: dict[str, _Builder] = {}
        self._retrieves: dict[str, _Builder] = {}
        self._custom: dict[str, _Builder] = {}

    # ---- 读取 ----

    @property
    def span(self) -> Span | None:
        """根 span（run）。"""
        if self._root is None or self._trace_start is None:
            return None
        return self._root.freeze(self._trace_start)

    def render_tree(self) -> str:
        root = self.span
        if root is None:
            return "(no trace)"
        lines = [f"trace ({root.duration_ms:.0f}ms)"]
        _render(root, lines, prefix="", is_last=True)
        return "\n".join(lines)

    # ---- 事件处理 ----

    def handle(self, event: Any) -> None:
        kind = event.type
        if kind == "agent_start":
            self._trace_start = event.timestamp
            self._root = _Builder(name="run", kind="run", start=event.timestamp)
            return
        if kind == "agent_end":
            self._close_turn(event.timestamp)
            if self._root is not None:
                self._root.attrs["_duration"] = event.timestamp - self._root.start
            return
        if self._root is None:
            return

        if kind == "turn_start":
            self._close_turn(event.timestamp)
            self._turn = _Builder(name=f"turn #{event.turn}", kind="turn", start=event.timestamp)
            self._root.children.append(self._turn)
        elif kind == "turn_end":
            self._close_turn(event.timestamp, stop_reason=event.stop_reason)
        elif kind == "model_call":
            self._add(
                _Builder(
                    name=f"{event.kind} ({event.model})",
                    kind="llm",
                    start=event.timestamp - (event.latency_ms or 0) / 1000,
                    attrs={
                        "_duration": (event.latency_ms or 0) / 1000,
                        "call": event.kind,
                        "provider": event.provider,
                        "input_tokens": _usage_field(event.usage, "input_tokens"),
                        "output_tokens": _usage_field(event.usage, "output_tokens"),
                        "attempts": _usage_field(event.usage, "attempts"),
                    },
                ),
            )
        elif kind == "tool_execution_start":
            builder = _Builder(name=event.name, kind="tool", start=event.timestamp)
            if self._capture_args and event.arguments:
                builder.attrs["args"] = _prepare_args(
                    event.arguments, redact=self._redact, max_chars=self._max_arg_chars
                )
            self._tools[event.tool_use_id] = builder
        elif kind == "tool_execution_end":
            builder = self._tools.pop(event.tool_use_id, None)
            if builder is not None:
                builder.attrs["_duration"] = event.timestamp - builder.start
                builder.status = "error" if event.is_error else "ok"
                preview = getattr(event, "result_preview", "")
                if preview:
                    builder.attrs["result"] = preview
                self._add(builder)
        elif kind == "retrieve_started":
            self._retrieves[event.query_hash] = _Builder(
                name=f"retrieve {event.source}", kind="retrieve", start=event.timestamp
            )
        elif kind == "retrieve_completed":
            builder = self._retrieves.pop(getattr(event, "query_hash", ""), None)
            if builder is None:
                builder = _Builder(
                    name=f"retrieve {event.source}",
                    kind="retrieve",
                    start=event.timestamp - event.latency,
                )
            builder.attrs["_duration"] = event.latency
            builder.attrs["results"] = event.result_count
            if event.scores:
                builder.attrs["top_score"] = round(max(event.scores), 4)
            builder.status = event.status
            self._add(builder)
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
            self._add(builder)
        elif kind == "span_start":
            builder = _Builder(
                name=event.name,
                kind="custom",
                start=event.timestamp,
                attrs=dict(event.attrs),
            )
            self._custom[event.span_id] = builder
            if event.parent_id is not None:
                parent = self._custom.get(event.parent_id) or self._tools.get(event.parent_id)
            else:
                parent = self._turn or self._root
            if parent is not None:
                parent.children.append(builder)
        elif kind == "span_end":
            builder = self._custom.pop(event.span_id, None)
            if builder is not None:
                builder.attrs["_duration"] = event.timestamp - builder.start
                builder.status = "error" if event.is_error else "ok"

    # ---- 内部 ----

    def _close_turn(self, timestamp: float, stop_reason: str | None = None) -> None:
        if self._turn is None:
            return
        self._turn.attrs["_duration"] = timestamp - self._turn.start
        if stop_reason is not None:
            self._turn.attrs["stop_reason"] = stop_reason
        self._turn = None

    def _add(self, builder: _Builder) -> None:
        """挂到当前工具 > 当前 turn > 根（工具内调 LLM 时 llm span 归到工具下）。"""
        tool_id = current_tool()
        parent = (
            (self._tools.get(tool_id) if tool_id is not None else None) or self._turn or self._root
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
    lines.append(f"{prefix}{connector}{label}  {detail}")
    child_prefix = prefix + ("    " if is_last else "│   ")
    for index, child in enumerate(span.children):
        _render(child, lines, child_prefix, index == len(span.children) - 1)


def attach_tracing(bus: EventBus, recorder: TraceRecorder) -> None:
    """订阅 tracing 相关事件（同步消费，保持事件顺序）。"""

    async def on_event(event: Any, context: Any) -> None:
        recorder.handle(event)

    for name in (
        Event.AGENT_START,
        Event.AGENT_END,
        Event.TURN_START,
        Event.TURN_END,
        Event.MODEL_CALL,
        Event.TOOL_EXECUTION_START,
        Event.TOOL_EXECUTION_END,
        Event.RETRIEVE_STARTED,
        Event.RETRIEVE_COMPLETED,
        Event.SPAN_START,
        Event.SPAN_END,
        Event.SESSION_AFTER_COMPACT,
    ):
        bus.on(name, on_event)


# ---------------------------------------------------------------------------
# 用户自定义 span：显式 bus 或当前 run 的 bus（contextvar）
# ---------------------------------------------------------------------------

_CUSTOM_STACK: ContextVar[tuple[str, ...]] = ContextVar("sec_custom_spans", default=())
_CURRENT_BUS: ContextVar[EventBus | None] = ContextVar("sec_current_bus", default=None)


@contextmanager
def bind_bus(bus: EventBus) -> Generator[None, None, None]:
    """把 bus 绑定到当前协程上下文（runner 在 run 内调用）。

    之后业务代码（含工具内部）可直接用 `async with span("name")`，
    无需显式传 bus。
    """
    token = _CURRENT_BUS.set(bus)
    try:
        yield
    finally:
        _CURRENT_BUS.reset(token)


def current_bus() -> EventBus | None:
    """当前 run 的 bus（不在 run 内时为 None）。"""
    return _CURRENT_BUS.get()


@asynccontextmanager
async def span(
    name: str,
    *,
    bus: EventBus | None = None,
    **attrs: Any,
) -> AsyncGenerator[str | None, None]:
    """给业务代码打点（可选能力）。

        # 在 run 内（或显式传 bus）
        async with span("fetch_profile", case_id="A1"):
            profile = await api.get_profile(...)

        # 显式指定 bus（run 外）
        async with span("warmup", bus=bus):
            ...

    无 bus 且不在 run 内时静默 no-op（yield None），不抛异常也不打点。
    """
    target = bus or _CURRENT_BUS.get()
    if target is None:
        yield None
        return

    stack = _CUSTOM_STACK.get()
    # parent 优先级：自定义 span 栈 > 当前执行的工具 > turn（None）
    parent_id = stack[-1] if stack else current_tool()
    span_id = new_span_id()
    token = _CUSTOM_STACK.set((*stack, span_id))
    await target.dispatch(
        Event.span_start(
            span_id=span_id,
            name=name,
            parent_id=parent_id,
            **redact_mapping(attrs),  # span attrs 同样脱敏（P1-8）
        )
    )
    try:
        yield span_id
    except Exception:
        await target.dispatch(Event.span_end(span_id=span_id, is_error=True))
        raise
    else:
        await target.dispatch(Event.span_end(span_id=span_id))
    finally:
        _CUSTOM_STACK.reset(token)
