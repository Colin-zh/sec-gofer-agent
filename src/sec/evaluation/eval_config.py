"""一次评估的固定条件（`Perturbation` + `EvalConfig`）。

**为什么单独成模块**：它与 `rsi.bounds.HarnessBounds` 是两件相反的事。

| | 谁定 | 能否变 |
| --- | --- | --- |
| `EvalConfig` | **人**（评估者） | 一次评估内锁定，RSI 不可碰 |
| `HarnessBounds` | 人（实验策略） | 界定 RSI **能改哪些字段** |

把两者放在同一个文件里，会让 `evaluation`（测量）被迫承载「搜索空间」的概念，
也会让 `import sec.evaluation` 顺手拉进 RSI 的边界逻辑。所以分家：
`EvalConfig` 留在测量侧，`HarnessBounds` 去 `src/sec/rsi/`。

设计文档：docs/notes/SecGoferAgent/rsi/bounds.md
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

__all__ = ["EvalConfig", "Perturbation"]


@dataclass(frozen=True, slots=True)
class Perturbation:
    """保持语义不变的扰动（抗偏差测试，**不是**改题）。"""

    shuffle_options: bool = False
    paraphrase_question: bool = False
    reorder_fields: bool = False
    seed: int = 0


@dataclass(frozen=True, slots=True)
class EvalConfig:
    """一次评估的固定条件。**RSI 不可修改本对象**。"""

    perturbation: Perturbation = field(default_factory=Perturbation)
    samples: int = 1
    confidence: float = 0.95
    thresholds: dict[str, float] = field(default_factory=dict)
    """`{指标名: 阈值}`；由 `evaluate(eval_config=…)` 注入并标成「已判定」。"""
    subset_seed: int | None = None

    def __post_init__(self) -> None:
        if self.samples < 1:
            raise ValueError("EvalConfig.samples must be >= 1")

    def variant(self, **changes: object) -> EvalConfig:
        """派生新配置（不原地改，保证一次评估内不可变）。"""
        return replace(self, **changes)
