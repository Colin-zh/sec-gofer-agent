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
) -> None:
    """挂载观测消费者（不传则自动创建，挂到 bus 上）。

    - `attach(bus)`：metrics + tracing 全开
    - `attach(bus, tracing=None)`：只开指标
    - `attach(bus, metrics=None)`：只开追踪
    - `attach(bus, metrics=实例)`：使用给定的实例（同时挂到 `bus.metrics`）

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
