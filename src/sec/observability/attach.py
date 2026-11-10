"""统一挂载观测消费者（指标 / 追踪）。

一个入口替代原来的 `attach` + `attach_tracing`：

    bus = EventBus()
    attach(bus)                              # 全开（自动建实例，挂到 bus 上）
    attach(bus, tracing=None)                # 只要指标（生产）
    attach(bus, metrics=my_registry)         # 自定义实例

挂载后通过 `bus.metrics` / `bus.tracing` 访问：

    print(bus.metrics.render_text())
    print(bus.tracing.render_tree())
"""

from __future__ import annotations

from typing import Any

from sec.observability.metrics import MetricsRegistry, _attach_metrics
from sec.observability.tracing import TraceRecorder, _attach_tracing
from sec.runtime.hooks import EventBus

_UNSET: Any = object()

__all__ = ["attach"]


def attach(
    bus: EventBus,
    *,
    metrics: MetricsRegistry | None | Any = _UNSET,
    tracing: TraceRecorder | None | Any = _UNSET,
    otel: bool | None = None,
    tracer_name: str = "sec",
) -> None:
    """挂载**全部**观测消费者（本地 + OTel），一个函数管完。

    | 调用 | 效果 |
    | --- | --- |
    | `attach(bus)` | metrics + tracing + OTel（装了 `opentelemetry-api` 时） |
    | `attach(bus, otel=False)` | 只要本地（metrics + tracing） |
    | `attach(bus, tracing=None)` | 只开 metrics |
    | `attach(bus, metrics=None)` | 只开 tracing |
    | `attach(bus, metrics=实例)` | 用给定实例（同时挂到 `bus.metrics`） |

    **`otel=None` 是「自动」**：装了 `opentelemetry-api` 就桥接，没装就静默跳过。
    OTel api 层在没有 `TracerProvider` 时是 no-op，所以默认开启不产生实际开销。

    同一消费者重复挂载会抛 `ValueError`；不同消费者可以分段挂载。
    """
    if metrics is _UNSET and tracing is _UNSET:
        # 无参调用 = 全开（只补未挂载的，可重复调用保持幂等）
        if getattr(bus, "metrics", None) is None:
            metrics = MetricsRegistry()
        if getattr(bus, "tracing", None) is None:
            tracing = TraceRecorder()

    if metrics is not _UNSET and metrics is not None:
        if getattr(bus, "metrics", None) is not None:
            raise ValueError("metrics already attached to this bus")
        _attach_metrics(bus, metrics)
        bus.metrics = metrics

    if tracing is not _UNSET and tracing is not None:
        if getattr(bus, "tracing", None) is not None:
            raise ValueError("tracing already attached to this bus")
        _attach_tracing(bus, tracing)
        bus.tracing = tracing

    if otel is not False and getattr(bus, "_otel_attached", False) is False:
        from sec.observability.otel import attach_otel

        if attach_otel(bus, tracer_name=tracer_name):
            bus._otel_attached = True  # type: ignore[attr-defined]
