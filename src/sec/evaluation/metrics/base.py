"""Metric 基类：对齐 ragas `BaseMetric`（`ascore(**columns) -> MetricResult`）。

关键约定（见 docs/notes/SecGoferAgent/evaluation/指标清单.md）：
- **签名即契约**：子类用显式命名参数声明所需列（ragas 新版风格），
  `required_columns()` 内省 `ascore` 的参数名，无显式 `_required_columns`。
- `_result()` 助手统一构造 `MetricResult`（`name` / `threshold` 自动填入）。
"""

from __future__ import annotations

import asyncio
import inspect
import typing as t

from sec.evaluation.metrics.result import Diagnosis, MetricResult, Status

__all__ = ["Metric"]


class Metric:
    """指标基类。子类定义 `ascore(**columns)`，列名即 ragas 列名。

    - **签名即契约**：`required_columns()` 内省 `ascore` 的参数名，无显式声明。
    - `_result()` 助手统一构造 `MetricResult`（`name` / `threshold` 自动填入）。
    """

    name: str
    threshold: float = 0.5
    lower_is_better: bool = False
    allowed_values: t.Any = (0.0, 1.0)
    ascore: t.Callable[..., t.Coroutine[t.Any, t.Any, MetricResult]]

    def score(self, **columns: t.Any) -> MetricResult:
        """同步包装（ragas 同款）；async 上下文里请用 `ascore`。"""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.ascore(**columns))
        raise RuntimeError("不能在 async 上下文里调用 score()，请用 ascore()")

    def required_columns(self) -> tuple[str, ...]:
        """内省 `ascore` 签名（ragas 风格：签名即契约）。"""
        params = inspect.signature(self.ascore).parameters
        return tuple(
            name
            for name, p in params.items()
            if name != "self"
            and p.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
        )

    def _result(
        self,
        value: float,
        *,
        reason: str = "",
        status: Status = "scored",
        diagnosis: Diagnosis | None = None,
        **traces: t.Any,
    ) -> MetricResult:
        """构造 `MetricResult`，`metric` / `threshold` 自动取自本指标。"""
        return MetricResult(
            metric=self.name,
            value=value,
            reason=reason,
            status=status,
            diagnosis=diagnosis,
            threshold=self.threshold,
            lower_is_better=self.lower_is_better,
            traces=traces,
        )
