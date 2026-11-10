"""OpenTelemetry 桥接：把 hooks 事件映射成 span / metrics。

**桥接，不是导出**：

| 我们做 | 不做 |
| --- | --- |
| 事件 → `start_span` / `set_attribute` / `add` | Exporter（OTLP/Jaeger/console） |
| `gen_ai.*` 语义约定 | Sampling |
| `sec.*` 独有属性 | `Resource`（service.name） |
| | W3C `traceparent` 跨进程传播 |

`opentelemetry-api` 是**零依赖**包（官方定位：「designed to be taken as a direct
dependency by libraries」），所以这里可以安全 import；没装时降级为 no-op。

设计文档：`docs/notes/SecGoferAgent/observability/otel.md`
"""

from __future__ import annotations

from typing import Any

from sec.runtime.hooks import Event, EventBus, HookContext
from sec.utils.logging import get_logger

try:  # pragma: no cover - 取决于是否安装 extra
    from opentelemetry import metrics as otel_metrics
    from opentelemetry import trace as otel_trace
except ImportError:  # pragma: no cover
    otel_trace = None  # type: ignore[assignment]
    otel_metrics = None  # type: ignore[assignment]


__all__ = ["otel_available"]


logger = get_logger(__name__)


def otel_available() -> bool:
    """`opentelemetry-api` 是否可用。"""
    return otel_trace is not None


def attach_otel(bus: EventBus, *, tracer_name: str = "sec") -> bool:
    """把 hooks 事件桥接到 OTel API。**内部实现**，公开入口是 `attach(bus, otel=)`。

    返回是否真的挂上了（没装 `opentelemetry-api` 时返回 `False` 且不报错）。
    """
    if otel_trace is None:
        logger.warning("opentelemetry-api not installed; otel bridge is a no-op")
        return False
    tracer = otel_trace.get_tracer(tracer_name)
    meter = otel_metrics.get_meter(tracer_name) if otel_metrics is not None else None
    bridge = _OtelBridge(tracer, meter)
    for name in (
        Event.AGENT_START,
        Event.TURN_START,
        Event.MODEL_CALL,
        Event.TOOL_EXECUTION_START,
        Event.TOOL_EXECUTION_END,
        Event.HANDOFF,
        Event.AGENT_END,
    ):
        bus.on(name, bridge.handle)
    return True


class _OtelBridge:
    """事件 → span / counter。

    | 事件 | OTel |
    | --- | --- |
    | `agent_start` | 开 `invoke_agent` span（root，scope 结束） |
    | `turn_start` | 开 `sec.turn` span |
    | `model_call` | 记 `gen_ai.client.token.usage` histogram |
    | `tool_execution_start/end` | 开 `execute_tool` span |
    | `handoff` | span event（不是新 span：交接是同一个 run 内的状态转移） |
    | `agent_end` | 关 scope |
    """

    def __init__(self, tracer: Any, meter: Any) -> None:
        self._tracer = tracer
        self._scope: Any = None
        self._turn_span: Any = None
        self._tool_spans: dict[str, Any] = {}
        self._token_hist = (
            meter.create_histogram(
                "gen_ai.client.token.usage", unit="token", description="LLM token 用量"
            )
            if meter is not None
            else None
        )
        self._latency_hist = (
            meter.create_histogram(
                "gen_ai.client.operation.duration", unit="s", description="模型调用耗时"
            )
            if meter is not None
            else None
        )

    async def handle(self, event: Any, ctx: HookContext) -> None:
        del ctx  # 当前不需要 session/progress；保留签名以兼容 bus
        kind = getattr(event, "type", "")

        if kind == "agent_start":
            self._start_agent(event)
        elif kind == "turn_start":
            self._start_turn(event)
        elif kind == "model_call":
            self._record_model_call(event)
        elif kind == "tool_execution_start":
            self._start_tool(event)
        elif kind == "tool_execution_end":
            self._end_tool(event)
        elif kind == "handoff":
            self._record_handoff(event)
        elif kind == "agent_end":
            self._end_agent()

    # ── 各事件的处理 ──
    def _start_agent(self, event: Any) -> None:
        self._scope = self._tracer.start_as_current_span(
            "invoke_agent", attributes={"gen_ai.operation.name": "invoke_agent"}
        )
        self._scope.__enter__()

    def _start_turn(self, event: Any) -> None:
        self._end_turn()
        self._turn_span = self._tracer.start_span(
            "sec.turn", attributes={"sec.turn": getattr(event, "turn", 0)}
        )

    def _end_turn(self) -> None:
        if self._turn_span is not None:
            self._turn_span.end()
            self._turn_span = None

    def _record_model_call(self, event: Any) -> None:
        record = getattr(event, "record", None)
        if record is None:
            return
        usage = getattr(record, "usage", None)
        attrs = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": str(getattr(record, "provider", "")),
            "gen_ai.request.model": str(getattr(record, "model", "")),
            "sec.call_kind": str(getattr(record, "kind", "")),
        }
        if usage is not None:
            if self._token_hist is not None:
                for direction, value in (
                    ("input", getattr(usage, "input_tokens", None)),
                    ("output", getattr(usage, "output_tokens", None)),
                ):
                    if value:
                        self._token_hist.record(value, {**attrs, "gen_ai.token.type": direction})
        latency = getattr(record, "latency_ms", None)
        if latency and self._latency_hist is not None:
            self._latency_hist.record(latency / 1000, attrs)

    def _start_tool(self, event: Any) -> None:
        tool_id = getattr(event, "tool_use_id", "")
        span = self._tracer.start_span(
            "execute_tool",
            attributes={
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": str(getattr(event, "name", "")),
                "sec.tool_use_id": tool_id,
            },
        )
        self._tool_spans[tool_id] = span

    def _end_tool(self, event: Any) -> None:
        tool_id = getattr(event, "tool_use_id", "")
        span = self._tool_spans.pop(tool_id, None)
        if span is None:
            return
        span.set_attribute("sec.tool.is_error", bool(getattr(event, "is_error", False)))
        span.end()

    def _record_handoff(self, event: Any) -> None:
        span = self._turn_span
        if span is None:
            return
        span.add_event(
            "handoff",
            {
                "sec.handoff.from": str(getattr(event, "from_agent", "")),
                "sec.handoff.to": str(getattr(event, "to_agent", "")),
            },
        )

    def _end_agent(self) -> None:
        self._end_turn()
        if self._scope is not None:
            self._scope.__exit__(None, None, None)
            self._scope = None
