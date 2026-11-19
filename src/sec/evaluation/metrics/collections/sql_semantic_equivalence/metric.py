"""SQLSemanticEquivalence：两条 SQL 的语义等价性（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["SQLSemanticEquivalence"]


class SQLSemanticEquivalence(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "sql_semantic_equivalence",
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
        self._init_threshold(threshold, 1.0)

    async def ascore(
        self,
        response: str,
        reference: str,
        reference_contexts: tuple[str, ...] | None = None,
    ) -> MetricResult:
        if not response.strip() or not reference.strip():
            return self._result(0.0, reason="response/reference 不能为空", status="error")
        p = await self.judge.noul(
            {
                "reference": reference,
                "response": response,
                "database_schema": "\n".join(reference_contexts or ()),
            },
            "两条 SQL 在同一数据库上是否语义等价（结果相同）？",
        )
        return self._result(min(1.0, max(0.0, p)))
