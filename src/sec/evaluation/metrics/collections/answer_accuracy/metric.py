"""AnswerAccuracy：回答与参考答案的一致度（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.judge import Judge

__all__ = ["AnswerAccuracy"]


class AnswerAccuracy(Metric):
    def __init__(self, judge: Judge, name: str = "answer_accuracy", threshold: float = 0.5) -> None:
        self.judge = judge
        self.name = name
        self.threshold = threshold

    async def ascore(self, user_input: str, response: str, reference: str) -> MetricResult:
        if not user_input or not response or not reference:
            return self._result(0.0, reason="缺 user_input/response/reference", status="error")
        score = await self.judge.score(
            {"query": user_input, "user_answer": response, "reference_answer": reference},
            "待评估回答与参考答案的一致程度？",
            levels=["完全不符", "部分相符", "完全相符"],
        )
        return self._result(min(1.0, max(0.0, score / 2.0)))
