"""ResponseGroundedness：回答是否被检索上下文支撑（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.judge import Judge

__all__ = ["ResponseGroundedness"]


class ResponseGroundedness(Metric):
    def __init__(
        self, judge: Judge, name: str = "response_groundedness", threshold: float = 0.5
    ) -> None:
        self.judge = judge
        self.name = name
        self.threshold = threshold

    async def ascore(self, response: str, retrieved_contexts: tuple[str, ...]) -> MetricResult:
        if not response or not retrieved_contexts:
            return self._result(0.0, reason="缺 response/retrieved_contexts", status="error")
        context = "\n".join(retrieved_contexts)
        if not response.strip() or not context.strip():
            return self._result(0.0)
        score = await self.judge.score(
            {"response": response, "context": context},
            "回答有多少内容能被上下文支撑？",
            levels=["无支撑", "部分支撑", "完全支撑"],
        )
        return self._result(min(1.0, max(0.0, score / 2.0)))
