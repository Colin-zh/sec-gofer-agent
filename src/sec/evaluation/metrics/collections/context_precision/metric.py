"""ContextPrecision：检索片段是否对回答问题有用（平均精度，ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

import typing as t

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = [
    "ContextPrecision",
    "ContextPrecisionWithReference",
    "ContextPrecisionWithoutReference",
    "ContextUtilization",
]


class _ContextPrecisionBase(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str,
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

    async def _verdicts(self, question: str, chunks: tuple[str, ...], answer: str) -> list[int]:
        state = {"question": question, "answer": answer, "chunks": list(chunks)}
        questions = {
            f"useful_{i}": {
                "type": "noul",
                "instructions": f"chunks 里第 {i} 个片段对回答该问题（以 answer 为准）有用吗？",
                "criteria": {"true": "有用", "false": "无用"},
            }
            for i in range(len(chunks))
        }
        answers = await self.judge.decide(state, questions)
        return [
            1 if float(answers[f"useful_{i}"]["noul"]) >= 0.5 else 0 for i in range(len(chunks))
        ]

    @staticmethod
    def _average_precision(verdicts: list[int]) -> float:
        cumsum = 0
        numerator = 0.0
        for i, v in enumerate(verdicts):
            cumsum += v
            if v:
                numerator += cumsum / (i + 1)
        return numerator / (cumsum + 1e-10) if cumsum else 0.0


class ContextPrecisionWithReference(_ContextPrecisionBase):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "context_precision_with_reference",
        threshold: float | None = None,
    ) -> None:
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            name=name,
            threshold=threshold,
        )

    async def ascore(
        self, user_input: str, reference: str, retrieved_contexts: tuple[str, ...]
    ) -> MetricResult:
        if not user_input or not reference or not retrieved_contexts:
            return self._result(
                0.0, reason="缺 user_input/reference/retrieved_contexts", status="error"
            )
        verdicts = await self._verdicts(user_input, retrieved_contexts, reference)
        return self._result(self._average_precision(verdicts))


class ContextPrecisionWithoutReference(_ContextPrecisionBase):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "context_precision_without_reference",
        threshold: float | None = None,
    ) -> None:
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            name=name,
            threshold=threshold,
        )

    async def ascore(
        self, user_input: str, response: str, retrieved_contexts: tuple[str, ...]
    ) -> MetricResult:
        if not user_input or not response or not retrieved_contexts:
            return self._result(
                0.0, reason="缺 user_input/response/retrieved_contexts", status="error"
            )
        verdicts = await self._verdicts(user_input, retrieved_contexts, response)
        return self._result(self._average_precision(verdicts))


class ContextPrecision(ContextPrecisionWithReference):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        threshold: float | None = None,
    ) -> None:
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            name="context_precision",
            threshold=threshold,
        )


class ContextUtilization(ContextPrecisionWithoutReference):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        threshold: float | None = None,
    ) -> None:
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            name="context_utilization",
            threshold=threshold,
        )
