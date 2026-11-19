"""CHRFScore：字符 n-gram F-score（sacrebleu，非 LLM）。"""

from __future__ import annotations

import typing as t

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult

__all__ = ["CHRFScore"]


class CHRFScore(Metric):
    def __init__(
        self,
        name: str = "chrf_score",
        kwargs: dict[str, t.Any] | None = None,
        threshold: float | None = None,
    ) -> None:
        self.name = name
        self.kwargs = kwargs or {}
        self._init_threshold(threshold, 0.5)

    async def ascore(self, reference: str, response: str) -> MetricResult:
        try:
            from sacrebleu import corpus_chrf  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ImportError(
                "sacrebleu is required for CHRFScore. "
                "Install it with `uv pip install sacrebleu`（或 `sec[eval]` extra）"
            ) from exc

        if not reference.strip() or not response.strip():
            return self._result(0.0, reason="reference 或 response 为空", status="skipped")

        score = corpus_chrf([response], [[reference]], **self.kwargs).score / 100
        return self._result(float(score))
