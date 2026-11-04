"""observability 包 —— 可观测性。

提供结构化日志、指标统计与调用链追踪，支撑调试与成本分析。
"""

from sec.observability.logging import (
    JsonFormatter,
    RedactFilter,
    bind,
    configure,
    get_logger,
    unbind,
)
from sec.observability.metrics import (
    CounterValue,
    HistogramValue,
    MetricsRegistry,
    attach,
)
from sec.observability.tracing import (
    Span,
    TraceRecorder,
    attach_tracing,
    bind_bus,
    current_bus,
    span,
)

__all__ = [
    "get_logger",
    "bind",
    "unbind",
    "configure",
    "JsonFormatter",
    "RedactFilter",
    "MetricsRegistry",
    "CounterValue",
    "HistogramValue",
    "attach",
    "TraceRecorder",
    "Span",
    "attach_tracing",
    "span",
    "bind_bus",
    "current_bus",
]
