"""MetricResult + Diagnosis：对齐 ragas value/reason/traces + sec 扩展。

- `value` / `reason` / `traces`：对齐 ragas `MetricResult`
- `metric` / `status` / `diagnosis` / `threshold` / `judged`：sec 扩展

ragas 故意不给 `MetricResult` 加 threshold（它是纯测量库）。sec 需要闸门——
自愈循环与 CI 卡口都问「过没过」——所以保留，但**把「未配阈值」显式标出来**：

| 字段 | 含义 |
| --- | --- |
| `threshold` | 生效的阈值（未配时是默认 0.5） |
| `threshold_explicit` | 这个阈值是不是**人配的** |
| `judged` | `status="scored"` 且阈值是人配的 |
| `passed` | 对**生效阈值**的机械比较 |

`passed` 与 `judged` 分开：`remedy` / 自愈循环靠 `passed` 决定「要不要纠正」，
而报告靠 `judged` 回答「这个结论到底算不算判过」。没配阈值时 `passed` 仍可算
（比如默认 0.5），但它**不该被读成权威结论**。

设计文档：docs/notes/SecGoferAgent/evaluation/report.md
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

DEFAULT_THRESHOLD: float = 0.5
"""未配阈值时的回退值。**不代表推荐值**——生产必须显式配。"""

__all__ = ["DEFAULT_THRESHOLD", "Diagnosis", "MetricResult"]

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
    threshold: float = DEFAULT_THRESHOLD
    lower_is_better: bool = False
    """`True` 时 `value <= threshold` 算通过（如 `NoiseSensitivity`，越低越好）。"""
    threshold_explicit: bool = False
    """`threshold` 是否由人配置（指标构造参数或 `EvalConfig.thresholds`）。"""

    @property
    def judged(self) -> bool:
        """这条结果能不能当「判过了」用（要求：有分且阈值是人配的）。"""
        return self.status == "scored" and self.threshold_explicit

    @property
    def passed(self) -> bool:
        """对**生效阈值**的机械比较（默认 0.5 也算，故不等于「已判定」）。"""
        if self.status != "scored":
            return False
        if self.lower_is_better:
            return self.value <= self.threshold
        return self.value >= self.threshold
