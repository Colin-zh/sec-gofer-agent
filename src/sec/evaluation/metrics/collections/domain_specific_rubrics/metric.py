"""DomainSpecificRubrics：按领域 rubric 打分（1~5，ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

import typing as t

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.domain_specific_rubrics.util import (
    DEFAULT_REFERENCE_FREE_RUBRICS,
    DEFAULT_WITH_REFERENCE_RUBRICS,
)
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["DomainSpecificRubrics", "RubricsScoreWithReference", "RubricsScoreWithoutReference"]


class DomainSpecificRubrics(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        rubrics: dict[str, str] | None = None,
        with_reference: bool = False,
        name: str = "domain_specific_rubrics",
        threshold: float | None = None,
    ) -> None:
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.with_reference = with_reference
        self.rubrics = rubrics or (
            DEFAULT_WITH_REFERENCE_RUBRICS if with_reference else DEFAULT_REFERENCE_FREE_RUBRICS
        )
        self.name = name
        self._init_threshold(threshold, 3.0)
        self.allowed_values = (1.0, 5.0)

    async def ascore(
        self,
        user_input: str | None = None,
        response: str | None = None,
        retrieved_contexts: list[str] | None = None,
        reference_contexts: list[str] | None = None,
        reference: str | None = None,
    ) -> MetricResult:
        levels = [self.rubrics.get(f"score{i}_description", str(i)) for i in range(1, 6)]
        score = await self.judge.score(
            {
                "user_input": user_input,
                "response": response,
                "retrieved_contexts": retrieved_contexts,
                "reference_contexts": reference_contexts,
                "reference": reference,
            },
            "按 rubric 给 response 打分（1~5）",
            levels=levels,
        )
        return self._result(score + 1.0)


class RubricsScoreWithoutReference(DomainSpecificRubrics):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        rubrics: dict[str, str] | None = None,
        name: str = "rubrics_score_without_reference",
        threshold: float | None = None,
    ) -> None:
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            rubrics=rubrics,
            with_reference=False,
            name=name,
            threshold=threshold,
        )


class RubricsScoreWithReference(DomainSpecificRubrics):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        rubrics: dict[str, str] | None = None,
        name: str = "rubrics_score_with_reference",
        threshold: float | None = None,
    ) -> None:
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            rubrics=rubrics,
            with_reference=True,
            name=name,
            threshold=threshold,
        )
