"""ToolCallF1：工具调用集合 F1（名称+参数精确匹配，ragas 同名，非 LLM）。"""

from __future__ import annotations

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.tool_call_f1.util import (
    calculate_f1_score,
    tool_call_to_hashable,
)
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import ToolCall, Turn

__all__ = ["ToolCallF1"]


class ToolCallF1(Metric):
    #: 单轮 / 多轮都支持（同 `ToolCallAccuracy`）。
    sample_type = None

    def __init__(self, name: str = "tool_call_f1", threshold: float | None = None) -> None:
        self.name = name
        self._init_threshold(threshold, 0.5)

    async def ascore(
        self,
        reference_tool_calls: tuple[ToolCall, ...],
        tools_called: tuple[ToolCall, ...] | None = None,
        turns: tuple[Turn, ...] | None = None,
    ) -> MetricResult:
        if tools_called is None and turns is None:
            return self._result(
                0.0, reason="样本没有 tools_called / turns，无法判定工具调用", status="skipped"
            )
        if tools_called is None:
            tools_called = tuple(
                call for turn in (turns or ()) for call in (turn.tools_called or ())
            )
        expected = {tool_call_to_hashable(c) for c in reference_tool_calls}
        actual = {tool_call_to_hashable(call) for call in tools_called}
        tp = len(actual & expected)
        fp = len(actual - expected)
        fn = len(expected - actual)
        return self._result(round(calculate_f1_score(tp, fp, fn), 4))
