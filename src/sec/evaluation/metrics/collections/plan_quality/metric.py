"""PlanQuality：计划质量与遵循度（对齐 deepeval `GoalAccuracyMetric` 的 plan 维度）。

与 `GoalAccuracyByUnit` **并列**，不是它的子项：

| | 问什么 | 明确不看 |
| --- | --- | --- |
| `GoalAccuracyByUnit` | 事情办成了吗 | 过程是否优雅 |
| `PlanQuality` | 计划清不清晰、有没有被遵循 | **正确性**（模板原文：excludes correctness） |

两者会背离——「歪打正着」是达成度高、计划分低；「按流程走但没成」反过来。
合成一个数会把这两种情况糊成同一个分，看不出该修 prompt 还是该修执行能力。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.evaluation.unit_scoring import mean_score, score_units
from sec.evaluation.units import unit_interactions
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["PlanQuality"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


class PlanQuality(Metric):
    """逐单元评「计划是否清晰完整 + 执行是否遵循」，跨单元平均。

    输出 0~1 连续分；**没有金标也可以跑**（它问的是过程，不是结果对不对）。
    """

    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "plan_quality",
        threshold: float | None = None,
    ) -> None:
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.plan_prompt = PromptDoc.load("get_plan_evaluation_score", base=_PROMPTS)

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        units = unit_interactions(turns)
        if not units:
            return self._result(
                0.0,
                reason="没有可评的交互单元（需要 user 请求 + assistant 回复成对出现）",
                status="skipped",
            )
        assert self.llm_provider is not None
        per_unit = await score_units(
            self.llm_provider,
            units,
            lambda unit: self.plan_prompt.render(task=unit.goal, steps_taken="\n".join(unit.steps)),
        )
        return self._result(
            mean_score(per_unit),
            reason=f"{len(per_unit)} 个交互单元的平均计划质量",
            units=[{"goal": u.goal, "score": u.score, "reason": u.reason} for u in per_unit],
        )
