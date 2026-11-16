"""SQLSemanticEquivalence：两条 SQL 的语义等价性（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.judge import Judge

__all__ = ["SQLSemanticEquivalence"]


class SQLSemanticEquivalence(Metric):
    def __init__(
        self, judge: Judge, name: str = "sql_semantic_equivalence", threshold: float = 1.0
    ) -> None:
        self.judge = judge
        self.name = name
        self.threshold = threshold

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
