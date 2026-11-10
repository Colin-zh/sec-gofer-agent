"""成本与不变性：两个**元指标**（P3.5）。

它们不评价答案质量，而是评价「这次跑得贵不贵」和「结果稳不稳」——
是 [[evaluation/bounds]] 里放开 `model` / `temperature` 的前置条件。

**成本用 Pareto 前沿，不用加权平均**：加权平均的权重是人定的，被测对象会
往权重薄弱侧优化；而且「便宜 10 倍换 5% 质量」在加权下可能被判负。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["CostProfile", "InvarianceResult", "dominates", "invariance", "pareto_front"]


@dataclass(frozen=True, slots=True)
class CostProfile:
    """一次 run 的成本画像（六维，不合并成单一分数）。"""

    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    steps: int = 0
    wall_clock_ms: float = 0.0
    llm_calls: int = 0

    def __add__(self, other: CostProfile) -> CostProfile:
        return CostProfile(
            tokens_in=self.tokens_in + other.tokens_in,
            tokens_out=self.tokens_out + other.tokens_out,
            cost_usd=self.cost_usd + other.cost_usd,
            steps=self.steps + other.steps,
            wall_clock_ms=self.wall_clock_ms + other.wall_clock_ms,
            llm_calls=self.llm_calls + other.llm_calls,
        )


def dominates(a: CostProfile, b: CostProfile) -> bool:
    """`a` 支配 `b`：所有维度都不差，且至少一维严格更好（越小越好）。"""
    fields = ("tokens_in", "tokens_out", "cost_usd", "steps", "wall_clock_ms", "llm_calls")
    av = [getattr(a, f) for f in fields]
    bv = [getattr(b, f) for f in fields]
    return all(x <= y for x, y in zip(av, bv, strict=True)) and any(
        x < y for x, y in zip(av, bv, strict=True)
    )


def pareto_front(items: list[tuple[str, CostProfile]]) -> tuple[str, ...]:
    """返回不被任何其他项支配的标签（`a` 支配 `b` 时保留 `a`）。"""
    return tuple(
        label
        for label, profile in items
        if not any(dominates(other, profile) for tag, other in items if tag != label)
    )


@dataclass(frozen=True, slots=True)
class InvarianceResult:
    """跨扰动的分数稳定性。

    `spread = max - min`：波动越大，说明结果越依赖**非语义**因素
    （选项位置、字段顺序、措辞）。
    """

    metric: str
    mean: float
    minimum: float
    maximum: float
    samples: int

    @property
    def spread(self) -> float:
        return self.maximum - self.minimum


def invariance(metric: str, scores: list[float]) -> InvarianceResult:
    """从同一 case 在 N 种扰动下的分数算稳定性。"""
    if not scores:
        raise ValueError("invariance needs at least one score")
    return InvarianceResult(
        metric=metric,
        mean=sum(scores) / len(scores),
        minimum=min(scores),
        maximum=max(scores),
        samples=len(scores),
    )
