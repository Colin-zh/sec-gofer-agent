"""Regex：正则断言（无 ragas 等价物）。"""

from __future__ import annotations

import re

from sec.evaluation.metrics._llm import clip
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult

__all__ = ["Regex"]


class Regex(Metric):
    """输出匹配正则（`search`，不要求整串匹配）。"""

    def __init__(
        self,
        pattern: str,
        name: str = "regex",
        flags: int = 0,
        threshold: float | None = None,
    ) -> None:
        self.pattern = pattern
        self.name = name
        self.flags = flags
        self._init_threshold(threshold, 1.0)

    async def ascore(self, response: str) -> MetricResult:
        match = re.search(self.pattern, response, self.flags)
        return self._result(
            1.0 if match else 0.0,
            reason="" if match else f"未匹配 /{self.pattern}/",
            diagnosis=None
            if match
            else Diagnosis(category="format_mismatch", evidence=(clip(response, 80),)),
        )
