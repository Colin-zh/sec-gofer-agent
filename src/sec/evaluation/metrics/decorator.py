"""自定义指标装饰器：对齐 ragas `decorator.py`（简化版）。

把普通函数包装成 `Metric` 实例（自动做输入列内省 + 结果范围校验）。
"""

from __future__ import annotations

import inspect
import typing as t

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.metrics.validators import get_validator_for_allowed_values

__all__ = ["discrete_metric", "numeric_metric", "ranking_metric"]


def _decorator(
    *,
    name: str | None,
    allowed_values: t.Any,
    threshold: float,
    params: dict[str, t.Any],
):
    def wrap(func: t.Callable[..., t.Any]) -> Metric:
        metric_name = name or func.__name__
        validator_cls = get_validator_for_allowed_values(allowed_values)
        is_async = inspect.iscoroutinefunction(func)

        class _Wrapped(Metric):
            def __init__(self) -> None:
                self.name = metric_name
                self._init_threshold(threshold, 0.5)
                self.allowed_values = allowed_values

            def required_columns(self) -> tuple[str, ...]:
                return tuple(inspect.signature(func).parameters)

            async def ascore(self, **columns: t.Any) -> MetricResult:
                try:
                    value = func(**{**params, **columns})
                    if is_async:
                        value = await value
                except Exception as exc:  # noqa: BLE001 — 自定义指标失败不中断整批
                    return MetricResult(
                        metric=self.name,
                        value=0.0,
                        reason=f"指标执行失败: {type(exc).__name__}: {exc}",
                        status="error",
                        threshold=self.threshold,
                    )
                validator = validator_cls()
                validator.name = self.name
                validator.allowed_values = self.allowed_values
                err = validator.validate(value)
                if err:
                    return MetricResult(
                        metric=self.name,
                        value=0.0,
                        reason=err,
                        status="error",
                        threshold=self.threshold,
                    )
                return MetricResult(
                    metric=self.name,
                    value=value,
                    threshold=self.threshold,
                )

        return _Wrapped()

    return wrap


def discrete_metric(
    *,
    name: str | None = None,
    allowed_values: list[str] | None = None,
    threshold: float | None = None,
    **params: t.Any,
):
    """离散指标装饰器：函数返回 `allowed_values` 之一。"""
    return _decorator(
        name=name,
        allowed_values=allowed_values if allowed_values is not None else ["pass", "fail"],
        threshold=0.5 if threshold is None else threshold,
        params=params,
    )


def numeric_metric(
    *,
    name: str | None = None,
    allowed_values: tuple[float, float] | range | None = None,
    threshold: float | None = None,
    **params: t.Any,
):
    """数值指标装饰器：函数返回区间内数值。"""
    return _decorator(
        name=name,
        allowed_values=allowed_values if allowed_values is not None else (0.0, 1.0),
        threshold=0.5 if threshold is None else threshold,
        params=params,
    )


def ranking_metric(
    *,
    name: str | None = None,
    allowed_values: int | None = None,
    threshold: float | None = None,
    **params: t.Any,
):
    """排序指标装饰器：函数返回指定长度的列表。"""
    return _decorator(
        name=name,
        allowed_values=allowed_values if allowed_values is not None else 2,
        threshold=0.5 if threshold is None else threshold,
        params=params,
    )
