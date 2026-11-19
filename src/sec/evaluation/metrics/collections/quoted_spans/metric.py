"""QuotedSpansAlignment：答案里的引用片段是否逐字来自检索上下文（非 LLM）。"""

from __future__ import annotations

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.quoted_spans.util import (
    count_matched_spans,
    extract_quoted_spans,
)
from sec.evaluation.metrics.result import MetricResult

__all__ = ["QuotedSpansAlignment"]


class QuotedSpansAlignment(Metric):
    def __init__(
        self,
        casefold: bool = True,
        min_span_words: int = 3,
        name: str = "quoted_spans_alignment",
        threshold: float | None = None,
    ) -> None:
        self.name = name
        self.casefold = casefold
        self.min_span_words = min_span_words
        self._init_threshold(threshold, 0.5)

    async def ascore(self, response: str, retrieved_contexts: tuple[str, ...]) -> MetricResult:
        spans = extract_quoted_spans(response, min_len=self.min_span_words)
        if not spans:
            return self._result(0.0, reason="response 里没有引用片段，无从核对", status="skipped")
        matched, total = count_matched_spans(
            spans, list(retrieved_contexts), casefold=self.casefold
        )
        score = matched / total if total > 0 else 0.0
        return self._result(score, reason=f"匹配 {matched}/{total} 个引用片段")
