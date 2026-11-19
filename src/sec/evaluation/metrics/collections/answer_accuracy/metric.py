"""AnswerAccuracy：回答与参考答案的一致度（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

import typing as t

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["AnswerAccuracy"]


class AnswerAccuracy(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "answer_accuracy",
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

    async def ascore(self, user_input: str, response: str, reference: str) -> MetricResult:
        if not user_input or not response or not reference:
            return self._result(0.0, reason="缺 user_input/response/reference", status="error")
        score = await self.judge.score(
            {"query": user_input, "user_answer": response, "reference_answer": reference},
            "待评估回答与参考答案的一致程度？",
            levels=["完全不符", "部分相符", "完全相符"],
        )
        return self._result(min(1.0, max(0.0, score / 2.0)))
