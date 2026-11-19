"""ResponseGroundedness：回答是否被检索上下文支撑（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["ResponseGroundedness"]


class ResponseGroundedness(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "response_groundedness",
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

    async def ascore(self, response: str, retrieved_contexts: tuple[str, ...]) -> MetricResult:
        if not response or not retrieved_contexts:
            return self._result(0.0, reason="缺 response/retrieved_contexts", status="error")
        context = "\n".join(retrieved_contexts)
        if not response.strip() or not context.strip():
            return self._result(0.0, reason="响应或上下文为空，不适用", status="skipped")
        score = await self.judge.score(
            {"response": response, "context": context},
            "回答有多少内容能被上下文支撑？",
            levels=["无支撑", "部分支撑", "完全支撑"],
        )
        return self._result(min(1.0, max(0.0, score / 2.0)))
