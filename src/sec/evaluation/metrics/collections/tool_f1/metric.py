"""ToolF1：工具调用集合的 F1（对齐 ragas `ToolCallF1`，非 LLM）。

解决什么问题：
    `ToolAccuracy` 对顺序极严（一位错位就 0）。真实并行/插队场景下更该问：
    **命中几个、多调几个、少调几个**——顺序不算，重复调用算多调。

Steps:
    1. 取实际调用（`tools_called` → `turns[*].tools_called` → trace 里的 tool span）
    2. 每条调用哈希成 `(name, frozenset(args))`——**只比 name + args，不比 output**
    3. 集合运算出 TP / FP / FN → `F1 = 2PR/(P+R)`

Usage:
    ```python
    metric = ToolF1()
    r = await metric.ascore(
        reference_tool_calls=(ToolCall("get_weather", {"city": "Paris"}),),
        tools_called=(
            ToolCall("get_weather", {"city": "Paris"}),
            ToolCall("get_uv", {"city": "Paris"}),
        ),
    )
    assert r.value == 0.6667     # TP=1 FP=1 FN=0
    ```

Attributes:
    name (`str`): 报告中的指标名，默认 `"tool_f1"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - **不会静默给 0**：三个数据源都没有 → `skipped`
    - 完全匹配才算命中（name + **全部参数**都相等）；参数值是 `str()` 后比
    - 顺序无关，**重复调用进 FP**（与上游一致：集合语义天然去重）
    - 两边都空 → `0.0`（上游 `calculate_f1_score` 对 0/0/0 返回 0；不是 1）
    - 结果 `round(…, 4)`（上游同）
"""

from __future__ import annotations

import typing as t

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections._tool import tool_calls_from
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.evaluation.sample import ToolCall, Turn
from sec.observability.tracing import Span

__all__ = ["ToolF1", "calculate_f1_score", "tool_call_to_hashable"]


def _hashable(value: t.Any) -> t.Any:
    """把可能含 dict/list/set 的值变成可哈希（递归）。"""
    if isinstance(value, dict):
        return frozenset((k, _hashable(v)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return tuple(_hashable(x) for x in value)
    if isinstance(value, set):
        return frozenset(_hashable(x) for x in value)
    return value


def tool_call_to_hashable(tc: ToolCall) -> tuple[str, t.Any]:
    """`(name, args)` 的哈希表示——**故意不含 `output`**（上游只比 name + args）。"""
    return (tc.name, _hashable({k: str(v) for k, v in tc.args.items()}))


def calculate_f1_score(true_positives: int, false_positives: int, false_negatives: int) -> float:
    """`2PR/(P+R)`；分母为 0 时返回 0.0（上游同）。"""
    precision = (
        true_positives / (true_positives + false_positives)
        if (true_positives + false_positives) > 0
        else 0.0
    )
    recall = (
        true_positives / (true_positives + false_negatives)
        if (true_positives + false_negatives) > 0
        else 0.0
    )
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


class ToolF1(Metric):
    """工具调用集合 F1（ragas 口径：name + 全部参数全等才算命中，顺序无关）。

    解决什么问题：
        「多调 / 少调」的定量惩罚，不受顺序干扰。

    Steps:
        1. 取实际调用（列 → 轮 → trace）
        2. 转成 `(name, args)` 集合
        3. TP/FP/FN → F1（round 4）

    Usage:
        ```python
        metric = ToolF1()
        result = await metric.ascore(reference_tool_calls=expected, trace=case.trace)
        ```

    Attributes:
        name: 指标名（默认 `"tool_f1"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        无数据源 → `skipped`；两边都空 → `0.0`；不调 LLM。
    """

    #: 单轮 / 多轮都支持（同 `ToolAccuracy`）。
    sample_type = None

    def __init__(self, name: str = "tool_f1", threshold: float | None = None) -> None:
        """初始化。

        Parameters:
            name (`str`):
                指标名，默认 `"tool_f1"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。
        """
        self.name = name
        self._init_threshold(threshold, 0.5)

    async def ascore(
        self,
        reference_tool_calls: tuple[ToolCall, ...],
        tools_called: tuple[ToolCall, ...] | None = None,
        turns: tuple[Turn, ...] | None = None,
        trace: Span | None = None,
    ) -> MetricResult:
        pred = tool_calls_from(tools_called=tools_called, turns=turns, trace=trace)
        if pred is None:
            return self._result(
                0.0,
                reason="样本没有 tools_called / turns / trace，无法判定工具调用",
                status="skipped",
            )

        expected = {tool_call_to_hashable(call) for call in reference_tool_calls}
        actual = {tool_call_to_hashable(call) for call in pred}
        tp = len(actual & expected)
        fp = len(actual - expected)
        fn = len(expected - actual)
        score = round(calculate_f1_score(tp, fp, fn), 4)
        return self._result(
            score,
            reason="" if score >= 1.0 else f"tp={tp} fp={fp} fn={fn}",
            diagnosis=None
            if score >= 1.0
            else Diagnosis(
                category="tool_call_mismatch",
                evidence=(f"多调={sorted(n for n, _ in actual - expected)[:5]}",)
                if fp
                else (f"少调={sorted(n for n, _ in expected - actual)[:5]}",),
            ),
            tp=tp,
            fp=fp,
            fn=fn,
        )
