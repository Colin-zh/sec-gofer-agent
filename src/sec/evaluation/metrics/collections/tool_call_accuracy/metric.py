"""ToolCallAccuracy：工具调用序列 + 参数对齐度（ragas 同名，非 LLM）。"""

from __future__ import annotations

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.tool_call_accuracy.util import (
    exact_match_args,
    sorted_key_for_tool_call,
)
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import ToolCall, Turn

__all__ = ["ToolCallAccuracy"]


def _tool_calls_of(turns: tuple[Turn, ...]) -> list[ToolCall]:
    """按轮收集工具调用（`Turn.tools_called` 是 per-turn 的）。"""
    return [call for turn in turns for call in (turn.tools_called or ())]


class ToolCallAccuracy(Metric):
    sample_type = "multi"

    def __init__(
        self,
        strict_order: bool = True,
        name: str = "tool_call_accuracy",
        threshold: float = 0.5,
    ) -> None:
        self.strict_order = strict_order
        self.name = name
        self.threshold = threshold

    async def ascore(
        self,
        turns: tuple[Turn, ...],
        reference_tool_calls: tuple[ToolCall, ...],
    ) -> MetricResult:
        pred = _tool_calls_of(turns)

        if not pred and not reference_tool_calls:
            return self._result(1.0)
        if not pred:
            return self._result(0.0, reason="无工具调用")
        if not reference_tool_calls:
            return self._result(0.0, reason="无参考工具调用")

        if not self.strict_order:
            pred = sorted(pred, key=sorted_key_for_tool_call)
            ref_sorted = sorted(reference_tool_calls, key=sorted_key_for_tool_call)
        else:
            ref_sorted = reference_tool_calls

        pred_seq = [tc.name for tc in pred]
        ref_seq = [tc.name for tc in ref_sorted]
        aligned = int(
            pred_seq == ref_seq if self.strict_order else sorted(pred_seq) == sorted(ref_seq)
        )

        score = 0.0
        compared = min(len(pred), len(ref_sorted))
        for ref, pr in zip(ref_sorted, pred, strict=False):
            if ref.name == pr.name:
                score += exact_match_args(pr.args, ref.args)
        score /= len(ref_sorted)
        if compared < len(ref_sorted):
            score *= compared / len(ref_sorted)
        return self._result(min(1.0, max(0.0, score * aligned)))
