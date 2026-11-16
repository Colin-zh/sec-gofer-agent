"""ContextRelevance：检索片段与问题的相关度（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.judge import Judge

__all__ = ["ContextRelevance"]


class ContextRelevance(Metric):
    def __init__(
        self, judge: Judge, name: str = "context_relevance", threshold: float = 0.5
    ) -> None:
        self.judge = judge
        self.name = name
        self.threshold = threshold

    async def ascore(self, user_input: str, retrieved_contexts: tuple[str, ...]) -> MetricResult:
        if not user_input or not retrieved_contexts:
            return self._result(0.0, reason="缺 user_input/retrieved_contexts", status="error")
        context = "\n".join(retrieved_contexts)
        if not user_input.strip() or not context.strip():
            return self._result(0.0)
        if user_input.strip() == context.strip() or context.strip() in user_input.strip():
            return self._result(0.0)
        score = await self.judge.score(
            {"user_input": user_input, "context": context},
            "这些检索片段与用户问题的相关程度？",
            levels=["不相关", "部分相关", "完全相关"],
        )
        return self._result(min(1.0, max(0.0, score / 2.0)))
