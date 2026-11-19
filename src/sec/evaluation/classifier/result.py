"""`Label` + `ClassificationResult`：分类器的输出模型（对齐 `metrics/result.py` 的位置）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sec.evaluation.metrics.result import Status

__all__ = ["NONE_LABEL", "ClassificationResult", "Label"]

NONE_LABEL = "NONE"
"""judge 说「没有一个标签合适」时的哨兵（`allow_none=True` 才出现）。"""


@dataclass(frozen=True, slots=True)
class Label:
    """一个可选标签。`description` 就是判定边界（分类模板里声明它是权威口径）。"""

    name: str
    description: str = ""

    def __str__(self) -> str:
        return self.name

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Label):
            return self.name == other.name
        if isinstance(other, str):
            return self.name == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.name)


@dataclass(frozen=True, slots=True)
class ClassificationResult:
    """一个分类器在一个样本上的判定。"""

    classifier: str
    label: str | None
    """`None` = `allow_none` 放弃 / 执行失败。"""
    expected: str | None = None
    reason: str = ""
    status: Status = "scored"
    traces: dict[str, Any] = field(default_factory=dict)

    @property
    def judged(self) -> bool:
        """有结论且样本声明了期望标签——只有这时才能说「判过了」。"""
        return self.status == "scored" and self.expected is not None

    @property
    def passed(self) -> bool:
        return self.judged and self.label == self.expected
