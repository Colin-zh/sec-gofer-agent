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
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sec.runtime.hooks import Event, EventBus, current_tool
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

    def __init__(self, name: str, bus: EventBus | None, attrs: dict[str, Any]) -> None:
        self._name = name
        self._explicit_bus = bus
        self._attrs = attrs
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
            parent_id=parent,
            **redact_mapping(self._attrs),
        )
        return span_id

    def _finish(self, is_error: bool) -> Any:
        assert self._span_id is not None
        return Event.span_end(span_id=self._span_id, is_error=is_error)

    def _close(self) -> None:
        if self._stack_token is not None:
            _CUSTOM_STACK.reset(self._stack_token)
            self._stack_token = None

    # ---- 同步：with ----

    def __enter__(self) -> str | None:
        span_id = self._begin()
        if span_id is None:
            return None
        self._loop = _CURRENT_LOOP.get()
        _dispatch_sync(self._loop, self._bus, self._event)
        return span_id

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._span_id is not None and self._bus is not None:
            _dispatch_sync(self._loop, self._bus, self._finish(exc is not None))
        self._close()

    # ---- 异步：async with ----

    async def __aenter__(self) -> str | None:
        span_id = self._begin()
        if span_id is None:
            return None
        await self._bus.dispatch(self._event)  # type: ignore[union-attr]
        return span_id

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._span_id is not None and self._bus is not None:
            await self._bus.dispatch(self._finish(exc is not None))
        self._close()


def span(
    name: str,
    *,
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

    无 bus 且不在 run 内时静默 no-op（yield None），不抛异常也不打点。
    """
    return _Span(name, bus, attrs)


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
