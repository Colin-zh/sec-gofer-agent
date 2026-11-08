"""指标统计。

订阅运行事件，聚合成 counter / histogram（固定桶，Prometheus 风格），
供成本分析、延迟监控与成功率观测。

用法：

    registry = MetricsRegistry()
    attach(bus, metrics=registry)
    await run(..., bus=bus)
    print(registry.render_text())     # 人读
    values = registry.snapshot()      # 程序用

不侵入 runner：metrics 只是事件总线上的「旁听者」。
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Any

from sec.runtime.hooks import Event, EventBus

# 延迟桶（毫秒）：10ms ~ 30s，覆盖首 token、单次调用、检索耗时
DEFAULT_BUCKETS_MS: tuple[float, ...] = (
    10.0,
    25.0,
    50.0,
    100.0,
    250.0,
    500.0,
    1000.0,
    2000.0,
    5000.0,
    10000.0,
    30000.0,
)

LabelKey = tuple[tuple[str, str], ...]


def _label_key(labels: dict[str, str]) -> LabelKey:
    return tuple(sorted(labels.items()))


def _fmt_labels(labels: dict[str, str]) -> str:
    if not labels:
        return ""
    inner = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
    return "{" + inner + "}"


@dataclass(frozen=True, slots=True)
class CounterValue:
    """单调递增计数。"""

    name: str
    labels: dict[str, str]
    value: float


@dataclass(frozen=True, slots=True)
class HistogramValue:
    """分布统计（计数 / 总和 / 均值 / 桶近似分位数）。"""

    name: str
    labels: dict[str, str]
    count: int
    sum: float
    avg: float
    p50: float | None
    p90: float | None


@dataclass
class _HistogramState:
    count: int = 0
    total: float = 0.0
    buckets: list[int] = field(default_factory=list)  # 与 DEFAULT_BUCKETS_MS 对齐


class MetricsRegistry:
    """内存指标注册表（单事件循环内使用，非线程安全）。"""

    def __init__(self, buckets: tuple[float, ...] = DEFAULT_BUCKETS_MS) -> None:
        self._buckets = buckets
        self._counters: dict[tuple[str, LabelKey], float] = {}
        self._histograms: dict[tuple[str, LabelKey], _HistogramState] = {}

    # ---- 写入 ----

    def counter(self, name: str, value: float = 1.0, **labels: str) -> None:
        key = (name, _label_key(labels))
        self._counters[key] = self._counters.get(key, 0.0) + value

    def histogram(self, name: str, value: float, **labels: str) -> None:
        key = (name, _label_key(labels))
        state = self._histograms.get(key)
        if state is None:
            state = _HistogramState(buckets=[0] * len(self._buckets))
            self._histograms[key] = state
        state.count += 1
        state.total += value
        index = bisect.bisect_left(self._buckets, value)
        if index >= len(state.buckets):
            index = len(state.buckets) - 1
        state.buckets[index] += 1

    # ---- 读取 ----

    def snapshot(self) -> tuple[CounterValue | HistogramValue, ...]:
        points: list[CounterValue | HistogramValue] = []
        for (name, label_key), value in self._counters.items():
            points.append(CounterValue(name=name, labels=dict(label_key), value=value))
        for (name, label_key), state in self._histograms.items():
            points.append(
                HistogramValue(
                    name=name,
                    labels=dict(label_key),
                    count=state.count,
                    sum=state.total,
                    avg=state.total / state.count if state.count else 0.0,
                    p50=self._quantile(state, 0.50),
                    p90=self._quantile(state, 0.90),
                )
            )
        points.sort(key=lambda p: (p.name, sorted(p.labels.items())))
        return tuple(points)

    def render_text(self) -> str:
        """人读格式（每行一个指标点）。"""
        lines: list[str] = []
        for point in self.snapshot():
            labels = _fmt_labels(point.labels)
            if isinstance(point, CounterValue):
                lines.append(f"{point.name}{labels} {point.value:g}")
                continue
            p50 = "-" if point.p50 is None else f"{point.p50:.0f}"
            p90 = "-" if point.p90 is None else f"{point.p90:.0f}"
            lines.append(
                f"{point.name}{labels} count={point.count} avg={point.avg:.1f} p50={p50} p90={p90}"
            )
        return "\n".join(lines)

    def _quantile(self, state: _HistogramState, q: float) -> float | None:
        """桶近似分位数（Prometheus histogram_quantile 思路）。"""
        if state.count == 0:
            return None
        target = q * state.count
        cumulative = 0
        for index, bucket_count in enumerate(state.buckets):
            if bucket_count == 0:
                continue
            cumulative += bucket_count
            if cumulative >= target:
                if index == 0:
                    return self._buckets[0]
                lower = self._buckets[index - 1]
                upper = self._buckets[index]
                return lower + (upper - lower) * (target / cumulative)
        return self._buckets[-1]


# ---------------------------------------------------------------------------
# 事件订阅：把已有事件翻译成指标
# ---------------------------------------------------------------------------

_METRIC_PREFIX = "sec"


def _attach_metrics(bus: EventBus, registry: MetricsRegistry) -> None:
    """订阅事件 → 自动采指标（重复 attach 同一 bus 会重复计数，调用方自行保证）。"""

    async def on_model_call(event: Any, context: Any) -> None:
        kind = str(event.kind or "chat")
        registry.counter(
            f"{_METRIC_PREFIX}.llm.calls",
            kind=kind,
            provider=event.provider,
            model=event.model,
        )
        if event.latency_ms is not None:
            registry.histogram(f"{_METRIC_PREFIX}.llm.latency_ms", event.latency_ms, kind=kind)
        usage = event.usage
        if usage is None:
            return
        for token_type, value in (
            ("input", usage.input_tokens),
            ("output", usage.output_tokens),
            ("cache_read", usage.cache_read_tokens),
            ("cache_write", usage.cache_write_tokens),
            ("reasoning", usage.reasoning_tokens),
        ):
            if value is not None:
                registry.counter(f"{_METRIC_PREFIX}.llm.tokens", value, kind=kind, type=token_type)
        if usage.cost_usd is not None:
            registry.counter(f"{_METRIC_PREFIX}.llm.cost_usd", usage.cost_usd, kind=kind)
        if usage.retries:
            registry.counter(f"{_METRIC_PREFIX}.llm.retries", usage.retries, kind=kind)

    async def on_message_end(event: Any, context: Any) -> None:
        if event.ttft_ms is not None:
            registry.histogram(f"{_METRIC_PREFIX}.message.ttft_ms", event.ttft_ms)
        if event.ttfr_ms is not None:
            registry.histogram(f"{_METRIC_PREFIX}.message.ttfr_ms", event.ttfr_ms)

    async def on_tool_end(event: Any, context: Any) -> None:
        registry.counter(
            f"{_METRIC_PREFIX}.tool.calls",
            tool=event.name or "unknown",
            is_error=str(event.is_error).lower(),
        )

    async def on_retrieve_completed(event: Any, context: Any) -> None:
        registry.histogram(
            f"{_METRIC_PREFIX}.retrieval.latency_ms",
            event.latency * 1000,
            source=event.source,
            status=event.status,
        )
        registry.histogram(
            f"{_METRIC_PREFIX}.retrieval.results", event.result_count, source=event.source
        )

    async def on_compact(event: Any, context: Any) -> None:
        registry.counter(f"{_METRIC_PREFIX}.context.compactions")
        registry.histogram(
            f"{_METRIC_PREFIX}.context.compacted_tokens",
            max(0, event.tokens_before - event.tokens_after),
        )

    async def on_compact_failed(event: Any, context: Any) -> None:
        registry.counter(f"{_METRIC_PREFIX}.context.compact_failed", reason=event.reason)

    async def on_turn_end(event: Any, context: Any) -> None:
        registry.counter(f"{_METRIC_PREFIX}.loop.turns", stop_reason=event.stop_reason)

    bus.on(Event.MODEL_CALL, on_model_call)
    bus.on(Event.MESSAGE_END, on_message_end)
    bus.on(Event.TOOL_EXECUTION_END, on_tool_end)
    bus.on(Event.RETRIEVE_COMPLETED, on_retrieve_completed)
    bus.on(Event.SESSION_AFTER_COMPACT, on_compact)
    bus.on(Event.SESSION_COMPACT_FAILED, on_compact_failed)
    bus.on(Event.TURN_END, on_turn_end)
