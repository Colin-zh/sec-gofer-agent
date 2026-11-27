"""字符串指标（对齐 ragas `collections/_string.py`；`StringSimilarity` 是 sec 的命名）。"""

from __future__ import annotations

from enum import Enum

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult

__all__ = ["DistanceMeasure", "ExactMatch", "StringPresence", "StringSimilarity"]


def _clip(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


class ExactMatch(Metric):
    """输出与参考**去掉两端空白后**完全相等（对齐 deepeval `ExactMatchMetric`）。"""

    def __init__(
        self,
        name: str = "exact_match",
        threshold: float | None = None,
    ) -> None:
        self.name = name
        self._init_threshold(threshold, 1.0)

    async def ascore(self, reference: str | None, response: str) -> MetricResult:
        if reference is None:
            return self._result(0.0, reason="case 无 reference，跳过", status="skipped")
        # 上游只 strip 两端空白：大小写与内部空白仍然敏感
        ok = response.strip() == reference.strip()
        return self._result(
            1.0 if ok else 0.0,
            reason="" if ok else f"期望 {_clip(reference)!r}，实际 {_clip(response)!r}",
            diagnosis=None
            if ok
            else Diagnosis(category="output_mismatch", evidence=(_clip(response),)),
        )


class StringPresence(Metric):
    """输出包含参考字符串（ragas 语义：`reference in response`，大小写敏感）。"""

    def __init__(
        self,
        name: str = "string_presence",
        threshold: float | None = None,
    ) -> None:
        self.name = name
        self._init_threshold(threshold, 1.0)

    async def ascore(self, reference: str | None, response: str) -> MetricResult:
        if reference is None:
            return self._result(0.0, reason="case 无 reference，跳过", status="skipped")
        ok = reference in response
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


class StringSimilarity(Metric):
    """字符串相似度：`1 − 归一化距离`（rapidfuzz，非 LLM）。

    四种距离（`distance_measure`）：
        - `LEVENSHTEIN`（默认）：编辑距离（插入/删除/替换各算 1）→ 归一化除以最长串长
        - `HAMMING`：只能替换、且要求**等长**（不等长时 rapidfuzz 只比到短的那段）
        - `JARO`：按「匹配字符能落在窗口内」算换位，长度差异惩罚弱
        - `JARO_WINKLER`：JARO + 前缀加成（前 4 个字符相同的越多分越高）
    """

    def __init__(
        self,
        distance_measure: DistanceMeasure = DistanceMeasure.LEVENSHTEIN,
        name: str = "string_similarity",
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
                "rapidfuzz is required for StringSimilarity. "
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
