"""MetricResult + Diagnosis：对齐 ragas value/reason/traces + sec 扩展。

- `value` / `reason` / `traces`：对齐 ragas `MetricResult`
- `metric` / `status` / `diagnosis` / `threshold`：sec 扩展

设计文档：docs/notes/SecGoferAgent/evaluation/指标清单.md
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = ["Diagnosis", "MetricResult"]

Status = Literal["scored", "skipped", "error"]


@dataclass(frozen=True, slots=True)
class Diagnosis:
    """「为什么没通过」的机读版本 —— 三段各有一个消费者。

    | 字段 | 谁消费 |
    | --- | --- |
    | `category` | **程序**（选哪个 Remedy） |
    | `evidence` | 报告（人看） |
    | `suggestion` | **模型**（塞回 prompt 让它改） |
    """

    category: str
    evidence: tuple[str, ...] = ()
    suggestion: str = ""


@dataclass(frozen=True, slots=True)
class MetricResult:
    """一个指标在一个样本上的判定。

    - `status == "scored"` 时才参与均分 / 通过率统计；
    - `status == "skipped"` = 不适用（缺上下文等），不计入失败；
    - `status == "error"` = 基础设施/解析失败，计入错误数而非分数。
    """

    metric: str
    value: float
    reason: str = ""
    traces: dict[str, Any] = field(default_factory=dict)
    status: Status = "scored"
    diagnosis: Diagnosis | None = None
    threshold: float = 0.5
    lower_is_better: bool = False
    """`True` 时 `value <= threshold` 算通过（如 `NoiseSensitivity`，越低越好）。"""

    @property
    def passed(self) -> bool:
        if self.status != "scored":
            return False
        if self.lower_is_better:
            return self.value <= self.threshold
        return self.value >= self.threshold
