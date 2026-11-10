"""observability 包 —— 可观测性（事件消费者）。

提供指标统计、调用链追踪与调用账本。
"""

from sec.observability.attach import attach
from sec.observability.metrics import (
    CounterValue,
    HistogramValue,
    MetricsRegistry,
)
from sec.observability.otel import otel_available
from sec.observability.tracing import (
    Span,
    TraceRecorder,
    bind_bus,
    current_bus,
    span,
)

__all__ = [
    "MetricsRegistry",
    "CounterValue",
    "HistogramValue",
    "attach",
    "otel_available",
    "TraceRecorder",
    "Span",
    "span",
    "bind_bus",
    "current_bus",
]
