"""SemanticSimilarity：reference 与 response 的 embedding 余弦相似度（非 LLM）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import cosine
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult

if TYPE_CHECKING:
    from sec.llm.embedding import Embedder

__all__ = ["SemanticSimilarity"]


class SemanticSimilarity(Metric):
    def __init__(
        self,
        embedder: Embedder,
        name: str = "semantic_similarity",
        threshold: float | None = None,
    ) -> None:
        self.name = name
        self.embedder = embedder
        self._init_threshold(threshold, 0.5)

    async def ascore(self, reference: str, response: str) -> MetricResult:
        if not (reference or "").strip() or not (response or "").strip():
            return self._result(0.0, reason="reference 或 response 为空", status="skipped")
        vectors = await self.embedder.embed([reference, response])
        score = cosine(vectors[0], vectors[1])
        return self._result(max(0.0, min(1.0, score)))
