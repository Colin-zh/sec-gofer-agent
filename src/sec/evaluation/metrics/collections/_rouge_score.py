"""ROUGE Score：reference 与 response 的 n-gram / LCS 重合（rouge_score，非 LLM）。"""

from __future__ import annotations

import typing as t

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult

__all__ = ["RougeScore"]


class RougeScore(Metric):
    def __init__(
        self,
        rouge_type: t.Literal["rouge1", "rougeL"] = "rougeL",
        mode: t.Literal["fmeasure", "precision", "recall"] = "fmeasure",
        name: str = "rouge_score",
        threshold: float | None = None,
    ) -> None:
        self.name = name
        self.rouge_type = rouge_type
        self.mode = mode
        self._init_threshold(threshold, 0.5)

    async def ascore(self, reference: str, response: str) -> MetricResult:
        try:
            from rouge_score import rouge_scorer  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ImportError(
                "rouge_score is required for RougeScore. "
                "Install it with `uv pip install rouge-score`（或 `sec[eval]` extra）"
            ) from exc

        if not reference.strip() or not response.strip():
            return self._result(0.0, reason="reference 或 response 为空", status="skipped")
        scorer = rouge_scorer.RougeScorer([self.rouge_type], use_stemmer=True)
        scores = scorer.score(reference, response)
        score = getattr(scores[self.rouge_type], self.mode)
        return self._result(float(score))
