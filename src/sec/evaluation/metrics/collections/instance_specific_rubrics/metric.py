"""InstanceSpecificRubrics：逐例 rubric 打分（1~5，ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

import typing as t

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["InstanceSpecificRubrics"]


class InstanceSpecificRubrics(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "instance_specific_rubrics",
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
        self._init_threshold(threshold, 3.0)
        self.allowed_values = (1.0, 5.0)

    async def ascore(
        self,
        rubrics: dict[str, str],
        user_input: str | None = None,
        response: str | None = None,
        retrieved_contexts: list[str] | None = None,
        reference_contexts: list[str] | None = None,
        reference: str | None = None,
    ) -> MetricResult:
        if not rubrics:
            return self._result(0.0, reason="必须提供 rubrics", status="error")
        levels = [rubrics.get(f"score{i}_description", str(i)) for i in range(1, 6)]
        score = await self.judge.score(
            {
                "user_input": user_input,
                "response": response,
                "retrieved_contexts": retrieved_contexts,
                "reference_contexts": reference_contexts,
                "reference": reference,
            },
            "按 rubrics 给 response 打分（1~5）",
            levels=levels,
        )
        return self._result(score + 1.0)
