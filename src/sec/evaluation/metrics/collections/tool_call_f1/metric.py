"""ToolCallF1：工具调用集合 F1（名称+参数精确匹配，ragas 同名，非 LLM）。"""

from __future__ import annotations

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.tool_call_f1.util import (
    calculate_f1_score,
    tool_call_to_hashable,
)
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import AIMessage, ToolCall

__all__ = ["ToolCallF1"]


class ToolCallF1(Metric):
    sample_type = "multi"

    def __init__(self, name: str = "tool_call_f1", threshold: float = 0.5) -> None:
        self.name = name
        self.threshold = threshold

    async def ascore(
        self,
        user_input: tuple,
        reference_tool_calls: tuple[ToolCall, ...],
    ) -> MetricResult:
        expected = {tool_call_to_hashable(c) for c in reference_tool_calls}
        actual: set = set()
        for m in user_input:
            if isinstance(m, AIMessage) and m.tool_calls:
                for c in m.tool_calls:
                    actual.add(tool_call_to_hashable(c))
        tp = len(actual & expected)
        fp = len(actual - expected)
        fn = len(expected - actual)
        return self._result(round(calculate_f1_score(tp, fp, fn), 4))
