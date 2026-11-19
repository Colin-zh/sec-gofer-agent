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
    #: 单轮 / 多轮都支持：单轮读 `tools_called`，多轮从 `turns[*].tools_called` 聚合。
    sample_type = None

    def __init__(
        self,
        strict_order: bool = True,
        name: str = "tool_call_accuracy",
        threshold: float | None = None,
    ) -> None:
        self.strict_order = strict_order
        self.name = name
        self._init_threshold(threshold, 0.5)

    async def ascore(
        self,
        reference_tool_calls: tuple[ToolCall, ...],
        tools_called: tuple[ToolCall, ...] | None = None,
        turns: tuple[Turn, ...] | None = None,
    ) -> MetricResult:
        if tools_called is None and turns is None:
            # 两个都没有 → 不是 0 分，是**没数据**（`run_eval` 出来的单轮样本现在会带
            # `tools_called`，没有说明这批样本压根没记录工具调用）
            return self._result(
                0.0, reason="样本没有 tools_called / turns，无法判定工具调用", status="skipped"
            )
        pred = list(tools_called or ()) or _tool_calls_of(turns or ())

        if not pred and not reference_tool_calls:
            return self._result(0.0, reason="没有实调也没有参考调用，不适用", status="skipped")
        if not pred:
            # 有期望、但一次都没调 → 真的漏了，算 0 分（这是有意义的判定）
            return self._result(0.0, reason="期望调用工具，但一次都没调")
        if not reference_tool_calls:
            # 没有参考轨迹 → 无从比对（不是「调错了」）
            return self._result(
                0.0, reason="样本没给 reference_tool_calls，无从比对", status="skipped"
            )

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
