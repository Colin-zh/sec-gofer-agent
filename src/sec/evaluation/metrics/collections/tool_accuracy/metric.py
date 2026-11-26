"""ToolAccuracy：工具调用序列的对齐度（对齐 ragas `ToolCallAccuracy`，非 LLM）。

解决什么问题：
    agent 有没有**按该走的顺序、带该带的参数**把工具调完。它比的是「轨迹」，
    不是「结果」——所以顺序错、参数错、少调了都要扣分，一票否决。

Steps:
    1. 取实际调用（`tools_called` → `turns[*].tools_called` → trace 里的 tool span）
    2. `strict_order=True`（默认）按原顺序比；`False` 时两边先按 `(name, args)` 排序再比
    3. 三段相乘：**参数分 × 覆盖惩罚 × 顺序因子**（上游同款）

Usage:
    ```python
    metric = ToolAccuracy()
    r = await metric.ascore(
        reference_tool_calls=(ToolCall("search", {"q": "退款"}), ToolCall("refund", {"id": "A1"})),
        tools_called=(ToolCall("search", {"q": "退款"}), ToolCall("refund", {"id": "A1"})),
    )
    assert r.value == 1.0
    ```

Attributes:
    strict_order (`bool`): 是否要求严格顺序（默认 `True`）。
    name (`str`): 报告中的指标名，默认 `"tool_accuracy"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - **不会静默给 0**：三个数据源都没有 → `skipped`（无法判定），不是 0 分
    - 两边都空 → `1.0`（无事可做也算做对了，上游同）
    - 实际空、金标非空 → `0.0`（真的漏了）
    - 金标空、实际非空 → `0.0`（调了不该调的，上游同）
    - `exact_match_args` 只比金标有的 key（多给参数不罚），值按 `str()` 比
    - 顺序因子是**乘**：一位错位 → 总分 0（这是上游最重的惩罚，不改成平均）
"""

from __future__ import annotations

import typing as t

from sec.evaluation.metrics._llm import clip
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections._tool import tool_calls_from
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.evaluation.sample import ToolCall, Turn
from sec.observability.tracing import Span

__all__ = ["ToolAccuracy", "exact_match_args", "sorted_key_for_tool_call"]


def sorted_key_for_tool_call(tc: ToolCall) -> tuple[str, ...]:
    """排序键：`(name, k1, v1, k2, v2, …)`，参数顺序无关（上游同款）。"""
    key = [tc.name]
    for name in sorted(tc.args):
        key.append(name)
        key.append(str(tc.args[name]))
    return tuple(key)


def exact_match_args(pred_args: dict[str, t.Any], ref_args: dict[str, t.Any]) -> float:
    """参数逐项精确匹配率（只比 `ref` 有的 key；`str(pred) == str(ref)` 才算中）。"""
    if not ref_args and not pred_args:
        return 1.0
    if not ref_args:
        return 0.0
    hits = 0.0
    for name in ref_args:
        if name in pred_args and str(pred_args[name]) == str(ref_args[name]):
            hits += 1.0
    return hits / len(ref_args)


class ToolAccuracy(Metric):
    """工具调用序列对齐：参数分 × 覆盖惩罚 × 顺序因子（ragas 口径）。

    解决什么问题：
        「该调的都调了吗、顺序对吗、参数带对了吗」——三个问题合成一个可上 CI 的数字。

    Steps:
        1. 取实际调用（列 → 轮 → trace）
        2. 需要时排序（`strict_order=False`）
        3. 参数分 × 覆盖惩罚 × 顺序因子

    Usage:
        ```python
        metric = ToolAccuracy(strict_order=False)   # 并行调用场景
        result = await metric.ascore(
            reference_tool_calls=(ToolCall("a", {}),),
            turns=turns,
        )
        ```

    Attributes:
        strict_order: 是否严格顺序。
        name: 指标名（默认 `"tool_accuracy"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        无数据源 → `skipped`；顺序错 → 0；不调 LLM。
    """

    #: 单轮读 `tools_called`/`trace`，多轮从 `turns[*].tools_called` 聚合。
    sample_type = None

    def __init__(
        self,
        strict_order: bool = True,
        name: str = "tool_accuracy",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            strict_order (`bool`):
                `True`（默认）要求调用序列与金标**完全同序**；`False` 时两边先按
                `(name, args)` 排序再比，用于并行调用场景。
            name (`str`):
                指标名，默认 `"tool_accuracy"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。
        """
        self.strict_order = strict_order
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
        ref = tuple(reference_tool_calls)
        # 上游口径：两边都空 = 1.0（无事可做也算做对）
        if not pred and not ref:
            return self._result(1.0, reason="没有实调也没有金标调用", aligned=True, coverage=1.0)

        if not pred:
            return self._result(
                0.0,
                reason="期望调用工具，但一次都没调",
                diagnosis=Diagnosis(
                    category="missing_tool_call",
                    evidence=tuple(tc.name for tc in ref)[:5],
                ),
                aligned=False,
                coverage=0.0,
            )
        if not ref:
            return self._result(
                0.0,
                reason="金标没有工具调用，但实际调了",
                diagnosis=Diagnosis(
                    category="unexpected_tool_call",
                    evidence=tuple(tc.name for tc in pred)[:5],
                ),
                aligned=False,
                coverage=0.0,
            )

        if not self.strict_order:
            pred = tuple(sorted(pred, key=sorted_key_for_tool_call))
            ref = tuple(sorted(ref, key=sorted_key_for_tool_call))

        pred_seq = [tc.name for tc in pred]
        ref_seq = [tc.name for tc in ref]
        aligned = pred_seq == ref_seq if self.strict_order else sorted(pred_seq) == sorted(ref_seq)

        compared = min(len(pred), len(ref))
        arg_scores: list[float] = []
        score = 0.0
        for ref_call, pred_call in zip(ref, pred, strict=False):
            if ref_call.name == pred_call.name:
                arg_score = exact_match_args(pred_call.args, ref_call.args)
                arg_scores.append(arg_score)
                score += arg_score
        score /= len(ref)

        coverage = compared / len(ref)
        if compared < len(ref):
            score *= coverage

        final = score * int(aligned)
        return self._result(
            float(min(1.0, max(0.0, final))),
            reason=(
                ""
                if final >= 1.0
                else (
                    f"顺序{'一致' if aligned else '不一致'}；"
                    f"逐位参数分 {[round(s, 2) for s in arg_scores]}；"
                    f"覆盖 {compared}/{len(ref)}；"
                    f"实调 {clip(', '.join(pred_seq), 60)}"
                )
            ),
            diagnosis=None
            if final >= 1.0
            else Diagnosis(
                category="tool_call_mismatch",
                evidence=(
                    f"pred={pred_seq[:6]}",
                    f"ref={ref_seq[:6]}",
                ),
            ),
            aligned=bool(aligned),
            coverage=round(coverage, 4),
            argument_scores=[round(s, 4) for s in arg_scores],
        )
