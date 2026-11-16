"""Judge 校准：量化「LLM 判定和人工标签差多少」。

**这是评估体系里最容易被跳过、也最该先做的一环。**

sec 现在的指标只会「出分」，从不回答「这个分可不可信」。LLM judge 不是事实真值：
不知道它和人工标签的一致度，`pass_rate` 就只是一个数字，没有解释力。

本模块拿一批**人工标注**样本跑同一个指标，算：

| 指标类型 | 相关系数 | 为什么 |
| --- | --- | --- |
| 二值（0/1）| **Cohen's κ** | 已扣除「瞎猜也会一致」的基线（`pe`） |
| 连续（0~1 分）| **Pearson r** | 线性相关，能看出方向与斜率 |

再配一个 `agreement_rate`（容差内完全一致的比例）和混淆矩阵。

```python
gold = [
    CalibrationSample(SingleTurnSample(user_input="…", response="…", reference="…"), 1.0),
    ...
]
report = await calibrate(ExactMatch(), gold)
print(report.render())     # κ=0.71（好）· 一致率 0.85 · n=20
```

κ 分级用 Landis & Koch（<0.4 差 / 0.4–0.6 中 / 0.6–0.8 好 / >0.8 优）。

**校准集必须与回归集分离**——既当考卷又当答案，κ 会虚高。

设计文档：docs/notes/SecGoferAgent/ragas借鉴规划.md（①）
"""

from __future__ import annotations

import asyncio
import math
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sec.evaluation.sample import EvaluationDataset, MultiTurnSample, SingleTurnSample
from sec.evaluation.validation import validate_metrics

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sec.evaluation.metrics.base import Metric

__all__ = [
    "CalibrationReport",
    "CalibrationSample",
    "cohen_kappa",
    "landis_koch",
    "pearson",
]


@dataclass(frozen=True, slots=True)
class CalibrationSample:
    """一条人工标注：样本 + 人给的分数。"""

    sample: SingleTurnSample | MultiTurnSample
    gold_value: float
    gold_reason: str = ""
    annotator: str = ""


@dataclass(frozen=True, slots=True)
class CalibrationReport:
    """一个指标 vs 人工标签的一致度。

    `correlation` 的含义取决于 `kind`：`"kappa"`（二值）或 `"pearson"`（连续）。
    """

    metric: str
    n: int
    kind: str
    correlation: float
    agreement_rate: float
    confusion: tuple[tuple[float, float, int], ...]
    passed: bool
    kappa_threshold: float
    skipped: int = 0

    @property
    def strength(self) -> str:
        """Landis & Koch 分级（仅 κ 有意义；Pearson 也给个粗档）。"""
        return landis_koch(self.correlation)

    def render(self) -> str:
        return (
            f"{self.metric}: {self.kind}={self.correlation:.3f}（{self.strength}）· "
            f"一致率 {self.agreement_rate:.2f} · n={self.n}"
            + (f" · 跳过 {self.skipped}" if self.skipped else "")
            + ("" if self.passed else f" · 未达阈值 {self.kappa_threshold}")
        )


def landis_koch(value: float) -> str:
    """Landis & Koch κ 分级（也用于给 Pearson 一个粗略口径）。"""
    if value >= 0.8:
        return "优"
    if value >= 0.6:
        return "好"
    if value >= 0.4:
        return "中"
    if value > 0.0:
        return "差"
    return "无一致性"


def cohen_kappa(gold: Sequence[float], pred: Sequence[float]) -> float:
    """二值/多类 Cohen's κ：`(po - pe) / (1 - pe)`。

    `pe` 是「两边各自独立按边缘分布瞎猜」的期望一致率，所以 κ 会惩罚
    「样本严重不平衡时的高一致率」（90% 都是 1 时，全猜 1 也能 90% 一致）。
    """
    if not gold:
        return 0.0
    total = len(gold)
    observed = sum(1 for g, p in zip(gold, pred, strict=True) if _same(g, p))
    gold_counts = Counter(gold)
    pred_counts = Counter(pred)
    expected = sum(
        (gold_counts[label] / total) * (pred_counts[label] / total) for label in gold_counts
    )
    po = observed / total
    if expected >= 1.0:  # 两边都是同一个单一类别
        return 1.0 if po >= 1.0 else 0.0
    return (po - expected) / (1.0 - expected)


def pearson(gold: Sequence[float], pred: Sequence[float]) -> float:
    """Pearson r；任一边零方差时返回 0.0（无法定义相关系数，不抛）。"""
    n = len(gold)
    if n < 2:
        return 0.0
    mean_g = sum(gold) / n
    mean_p = sum(pred) / n
    cov = sum((g - mean_g) * (p - mean_p) for g, p in zip(gold, pred, strict=True))
    var_g = sum((g - mean_g) ** 2 for g in gold)
    var_p = sum((p - mean_p) ** 2 for p in pred)
    if var_g == 0.0 or var_p == 0.0:
        return 0.0
    return cov / math.sqrt(var_g * var_p)


async def calibrate(
    metric: Metric,
    gold: Sequence[CalibrationSample],
    *,
    kappa_threshold: float = 0.6,
    agreement_tolerance: float = 1e-6,
    timeout_per_metric: float | None = None,
) -> CalibrationReport:
    """拿人工标注跑指标，出一致度报告。

    Args:
        metric: 待校准的指标。
        gold: 人工标注样本。**应当已经是留出集**——本函数不做拆分，因为正确的顺序是
            「先用 `EvaluationDataset.split()` 拆 → 在 train 上调 → 在 test 上标注并校准」。
            同一批数据既当考卷又当答案，�� 会虚高。
        kappa_threshold: `correlation` 的合格线（默认 0.6 = Landis & Koch「好」）。
        agreement_tolerance: 判定「完全一致」的容差；连续指标请调大（如 0.1）。
        timeout_per_metric: 单指标时长上限（秒）；超时计进 `skipped`。

    Raises:
        ValueError: 校准集为空 / 样本缺指标所需的列 / 全部被跳过。
    """
    if not gold:
        raise ValueError("校准集为空：calibrate() 至少需要 1 条人工标注")

    samples = [item.sample for item in gold]
    validate_metrics(samples, (metric,))

    gold_values: list[float] = []
    predicted: list[float] = []
    skipped = 0

    for item in gold:
        columns = item.sample.to_dict()
        cols = {c: columns.get(c) for c in metric.required_columns()}
        try:
            if timeout_per_metric is None:
                result = await metric.ascore(**cols)
            else:
                async with asyncio.timeout(timeout_per_metric):
                    result = await metric.ascore(**cols)
        except TimeoutError:
            skipped += 1
            continue
        if result.status != "scored":
            skipped += 1
            continue
        gold_values.append(float(item.gold_value))
        predicted.append(float(result.value))

    if not gold_values:
        raise ValueError(f"校准集里没有任何一条被指标成功打分（{skipped} 条被跳过）")

    binary = all(_is_binary(v) for v in [*gold_values, *predicted])
    kind = "kappa" if binary else "pearson"
    correlation = cohen_kappa(gold_values, predicted) if binary else pearson(gold_values, predicted)
    agreement = sum(
        1 for g, p in zip(gold_values, predicted, strict=True) if abs(g - p) <= agreement_tolerance
    ) / len(gold_values)

    pairs = Counter((round(g, 4), round(p, 4)) for g, p in zip(gold_values, predicted, strict=True))
    confusion = tuple(
        (g, p, count) for (g, p), count in sorted(pairs.items(), key=lambda kv: (-kv[1], kv[0]))
    )

    return CalibrationReport(
        metric=getattr(metric, "name", type(metric).__name__),
        n=len(gold_values),
        kind=kind,
        correlation=correlation,
        agreement_rate=agreement,
        confusion=confusion,
        passed=correlation >= kappa_threshold,
        kappa_threshold=kappa_threshold,
        skipped=skipped,
    )


def calibration_dataset(gold: Sequence[CalibrationSample]) -> EvaluationDataset:
    """把校准样本包成 `EvaluationDataset`，方便直接用 `split()` 拆留出集。"""
    return EvaluationDataset("calibration", tuple(item.sample for item in gold))


def _is_binary(value: float) -> bool:
    return value in (0.0, 1.0)


def _same(left: float, right: float) -> bool:
    return abs(left - right) <= 1e-6
