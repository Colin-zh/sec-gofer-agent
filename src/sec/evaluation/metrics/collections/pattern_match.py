"""PatternMatch：回答整串是否匹配正则（对齐 deepeval `PatternMatchMetric`）。

解决什么问题：
    「格式类」硬约束的**零模型**校验——输出必须是 `2026-01-31` 这种日期、必须是 11 位手机号、
    必须是纯数字单号。这类要求用 LLM 判又贵又不稳，用正则可以精确判定。

Steps:
    1. 取出 `response`，按上游做法先 `strip()` 两端空白
    2. 用 `re.compile(pattern, flags).fullmatch(response)` 做**整串**匹配
    3. 命中 → 1.0；未命中 → 0.0 + `format_mismatch` 诊断

Usage:
    ```python
    from sec.evaluation.metrics.collections import PatternMatch

    metric = PatternMatch(pattern=r"\\d{4}-\\d{2}-\\d{2}")
    await metric.ascore(response="2026-01-31")          # 1.0
    await metric.ascore(response="下单日期 2026-01-31")  # 0.0（整串不匹配）
    ```

Attributes:
    pattern (`str`): 正则表达式本体。
    name (`str`): 报告中的指标名，默认 `"pattern_match"`。
    ignore_case (`bool`): 是否忽略大小写（对齐上游 `re.IGNORECASE`）。

Contract:
    - `fullmatch` 而非 `search`：回答前后多一个字都算不通过（与 deepeval 1:1）
    - 只 `strip()` 两端空白；大小写敏感（除非 `ignore_case=True`）
    - 非法正则 → 构造期 `ValueError`
    - 空 `response` → `0.0`（不 `skipped`：空输出确实违反格式要求）
"""

from __future__ import annotations

import re

from sec.evaluation.metrics._llm import clip
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult

__all__ = ["PatternMatch"]


class PatternMatch(Metric):
    """回答**整串**匹配正则（`fullmatch`，对齐 deepeval `PatternMatchMetric`）。

    解决什么问题：
        精确校验结构化格式（日期、单号、手机号、纯数字…），零模型零成本。

    Steps:
        1. `response.strip()`
        2. `re.compile(pattern, flags).fullmatch(...)`
        3. 命中 1.0 / 未命中 0.0 + `format_mismatch`

    Usage:
        ```python
        metric = PatternMatch(pattern=r"\\d{4}-\\d{2}-\\d{2}")
        result = await metric.ascore(response="2026-01-31")
        assert result.value == 1.0
        ```

    Attributes:
        pattern: 正则表达式。
        name: 指标名（默认 `"pattern_match"`）。
        ignore_case: 是否忽略大小写。

    Contract:
        `fullmatch` 语义；非法正则构造期报 `ValueError`；空输入判 0。
    """

    def __init__(
        self,
        pattern: str,
        name: str = "pattern_match",
        ignore_case: bool = False,
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            pattern (`str`):
                正则表达式，按**整串**匹配（`fullmatch`）。
            name (`str`):
                指标名，默认 `"pattern_match"`。
            ignore_case (`bool`):
                是否忽略大小写，默认 `False`（与上游一致）。
            threshold (`float | None`):
                通过阈值，默认 `1.0`（0/1 指标必须全中）。

        Raises:
            ValueError: `pattern` 不是合法正则。
        """
        try:
            self._compiled = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        except re.error as exc:  # pragma: no cover - 取决于用户输入
            raise ValueError(f"Invalid regex pattern: {pattern} — {exc}") from exc
        self.pattern = pattern
        self.name = name
        self.ignore_case = ignore_case
        self._init_threshold(threshold, 1.0)

    async def ascore(self, response: str) -> MetricResult:
        text = response.strip()
        matched = self._compiled.fullmatch(text) is not None
        return self._result(
            1.0 if matched else 0.0,
            reason=""
            if matched
            else f"整串未匹配 /{self.pattern}/（需 fullmatch）：{clip(text, 80)!r}",
            diagnosis=None
            if matched
            else Diagnosis(category="format_mismatch", evidence=(clip(text, 80),)),
        )
