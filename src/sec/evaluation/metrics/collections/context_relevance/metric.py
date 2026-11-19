"""ContextRelevance：检索片段与问题的相关度（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["ContextRelevance"]


class ContextRelevance(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "context_relevance",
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

    async def ascore(self, user_input: str, retrieved_contexts: tuple[str, ...]) -> MetricResult:
        if not user_input or not retrieved_contexts:
            return self._result(0.0, reason="缺 user_input/retrieved_contexts", status="error")
        context = "\n".join(retrieved_contexts)
        if not user_input.strip() or not context.strip():
            return self._result(0.0, reason="问题或检索上下文为空，不适用", status="skipped")
        if user_input.strip() == context.strip() or context.strip() in user_input.strip():
            # 检索内容就是问题本身（或它的子串）→ 复制粘贴式的退化输入，判 0 分没有意义
            return self._result(
                0.0, reason="检索上下文与问题重复（疑似退化输入）", status="skipped"
            )
        score = await self.judge.score(
            {"user_input": user_input, "context": context},
            "这些检索片段与用户问题的相关程度？",
            levels=["不相关", "部分相关", "完全相关"],
        )
        return self._result(min(1.0, max(0.0, score / 2.0)))
