"""改完留不留：三个判定闸（**预留**）。

`ReportDiff.accepted` 现在的口径是「有改善且无回退」——那是**贪心**，拿浮点比大小。
三个闸是给它加严格性，各自解决一类假进步：

| 闸 | 解决 | 一句话 |
| --- | --- | --- |
| `noise_floor` | 把抖动当进步 | 提升必须超过评测噪声才认 |
| `leakage_check` | reward hacking | 新指令里不许出现回归集的答案 |
| `consistency` | 靠个别样本拉均值 | 提升要在多数样本上同向 |

**`noise_floor` 的口径来自 HDA**（arXiv:2610.22466）：先做逐样本配对显著性检验，
不显著就停止归因；过了再用噪声下限卡幅度。论文的核心结论是——harness 演化出来的
多数增益其实来自「过拟合」与「测试时算力」，真正可泛化的残差常常很小。详见
`rsi/guard.md`。

**未实现的显式 raise**：静默放行等于「假装检查过了」，那正是本模块要防的东西。

设计文档：docs/notes/SecGoferAgent/rsi/guard.md
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "Consistency",
    "GuardVerdict",
    "Leakage",
    "check_consistency",
    "check_leakage",
    "noise_floor",
]


@dataclass(frozen=True, slots=True)
class GuardVerdict:
    """一个闸的结论（与 `rsi.bounds.DiffVerdict` 同形，方便串起来）。"""

    allowed: bool
    reason: str


@dataclass(frozen=True, slots=True)
class Leakage(GuardVerdict):
    """泄漏检查结论；`overlaps` 是被判为泄漏的 n-gram。"""

    overlaps: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Consistency(GuardVerdict):
    """方向一致性结论；`improved_ratio` = 变好的样本占比。"""

    improved_ratio: float = 0.0


def noise_floor(
    correlation: float,
    *,
    base: float = 0.02,
    scale: float = 0.10,
) -> float:
    """这条评估的**噪声下限**：`delta` 超过它才算真改进。

    意图（未实现），分两层：

    1. **显著性**：逐样本配对 bootstrap，不通过就直接判「无改进」。
    2. **幅度**：`required = base + scale * (1 - clamp(correlation, 0, 1))`

    `correlation` 取 `evaluation.calibration.CalibrationReport.correlation`
    （judge 与人工标签的 κ / Pearson）。相关越低，同样的 delta 越不可信，
    要求的门槛就越高——这是别的 harness 做不到的（它们只能靠重复采样估噪声）。

    Args:
        correlation: judge 校准的相关系数（0~1）；没有校准时该怎么传见 doc。
        base: 相关完美时仍需跨过的最小 delta（默认 0.02）。
        scale: 相关为 0 时额外要求的 delta（默认 0.10）。

    Raises:
        NotImplementedError: 尚未实现（见 rsi/guard.md）。
    """
    raise NotImplementedError(
        "noise_floor 未实现：先跑 evaluation.calibration 拿到 correlation，"
        "再按 rsi/guard.md 的公式落地"
    )


def check_leakage(
    candidate_texts: Sequence[str],
    references: Sequence[str],
    *,
    ngram: int = 5,
    threshold: float = 0.3,
) -> Leakage:
    """候选改动里是否混进了回归集答案（内容级泄漏）。

    意图（未实现）：把 `candidate_texts` 与 `references` 都做字符 n-gram，
    重叠比例超过 `threshold` 就拒绝。

    为什么需要它：`check_diff` 只能保证「没碰 meta 字段」，管不了「把答案写进
    prompt」。那种情况下分数确实会涨，因为作弊生效了。

    Raises:
        NotImplementedError: 尚未实现（见 rsi/guard.md）。
    """
    raise NotImplementedError("check_leakage 未实现：见 rsi/guard.md")


def check_consistency(
    baseline: Sequence[float],
    candidate: Sequence[float],
    *,
    min_ratio: float = 0.6,
) -> Consistency:
    """同一改动是否在**多数样本**上同向（防「靠个别样本拉均值」）。

    意图（未实现）：`improved_ratio = 变好样本数 / 总样本数`，
    低于 `min_ratio` 就拒绝——即使均值涨了。

    Raises:
        NotImplementedError: 尚未实现（见 rsi/guard.md）。
    """
    raise NotImplementedError("check_consistency 未实现：见 rsi/guard.md")
