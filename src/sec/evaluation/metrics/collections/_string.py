"""字符串指标（对齐 ragas `collections/_string.py`）。"""

from __future__ import annotations

from enum import Enum

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult

__all__ = ["DistanceMeasure", "ExactMatch", "NonLLMStringSimilarity", "StringPresence"]


def _norm(text: str) -> str:
    """归一化：折叠空白 + 去首尾 + 小写。"""
    return " ".join(text.split()).lower()


def _clip(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


class ExactMatch(Metric):
    """输出 == 参考（可选归一化空白与大小写，`normalize` 为 sec 扩展）。"""

    def __init__(
        self,
        name: str = "exact_match",
        normalize: bool = True,
        threshold: float | None = None,
    ) -> None:
        self.name = name
        self.normalize = normalize
        self._init_threshold(threshold, 1.0)

    async def ascore(self, reference: str | None, response: str) -> MetricResult:
        if reference is None:
            return self._result(0.0, reason="case 无 reference，跳过", status="skipped")
        got, want = response, reference
        if self.normalize:
            got, want = _norm(got), _norm(want)
        ok = got == want
        return self._result(
            1.0 if ok else 0.0,
            reason="" if ok else f"期望 {_clip(reference)!r}，实际 {_clip(response)!r}",
            diagnosis=None
            if ok
            else Diagnosis(category="output_mismatch", evidence=(_clip(response),)),
        )


class StringPresence(Metric):
    """输出包含参考字符串（ragas 语义：单串子串匹配）。"""

    def __init__(
        self,
        name: str = "string_presence",
        ignore_case: bool = False,
        threshold: float | None = None,
    ) -> None:
        self.name = name
        self.ignore_case = ignore_case
        self._init_threshold(threshold, 1.0)

    async def ascore(self, reference: str | None, response: str) -> MetricResult:
        if reference is None:
            return self._result(0.0, reason="case 无 reference，跳过", status="skipped")
        haystack = response.lower() if self.ignore_case else response
        needle = reference.lower() if self.ignore_case else reference
        ok = needle in haystack
        return self._result(
            1.0 if ok else 0.0,
            reason="" if ok else f"缺少片段: {reference!r}",
            diagnosis=None if ok else Diagnosis(category="missing_fact", evidence=(reference,)),
        )


class DistanceMeasure(Enum):
    LEVENSHTEIN = "levenshtein"
    HAMMING = "hamming"
    JARO = "jaro"
    JARO_WINKLER = "jaro_winkler"


class NonLLMStringSimilarity(Metric):
    """字符串距离相似度（rapidfuzz，非 LLM）。"""

    def __init__(
        self,
        distance_measure: DistanceMeasure = DistanceMeasure.LEVENSHTEIN,
        name: str = "non_llm_string_similarity",
        threshold: float | None = None,
    ) -> None:
        self.name = name
        self.distance_measure = distance_measure
        self._init_threshold(threshold, 0.5)

    async def ascore(self, reference: str, response: str) -> MetricResult:
        try:
            from rapidfuzz import distance
        except ImportError as exc:
            raise ImportError(
                "rapidfuzz is required for NonLLMStringSimilarity. "
                "Install it with `uv pip install rapidfuzz`（或 `sec[eval]` extra）"
            ) from exc
        measure = {
            DistanceMeasure.LEVENSHTEIN: distance.Levenshtein,
            DistanceMeasure.HAMMING: distance.Hamming,
            DistanceMeasure.JARO: distance.Jaro,
            DistanceMeasure.JARO_WINKLER: distance.JaroWinkler,
        }[self.distance_measure]
        score = 1.0 - measure.normalized_distance(reference, response)
        return self._result(float(score))
