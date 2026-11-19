"""Prompt 优化：受 `HarnessBounds` 约束的指令搜索（ragas `optimizers/` 的缩小版）。

**ragas 怎么选的**（本模块的设计依据）：

- **变异对象**：指标自己的 prompt（`metric.get_prompts()` → `{prompt 名: instruction}`），
  不是被测 agent 的配置。一个指标可能有多个 prompt（`SummaryScore` 有 3 个）。
- **初始种群**：`population_size-1` 个候选由 LLM「反推」出一段能解释标注的
  instruction，外加**原始 instruction 作种子**（保证不劣于基线）。
- **变异**：① feedback mutation：拿判错的样本问「为什么错」→ 改写；
  ② cross-over：两条父代 instruction 合成子代。
- **判据**：在人工标注集上跑整个指标得 `y_pred`；`y_true` 是人工的 `metric_output`；
  分数 = `loss_fn(y_true, y_pred)`。
- **选择**：取 loss 最优的候选。

**ragas 不需要 bounds**：搜索空间只有 instruction 文本，碰不到护栏 / `max_steps` /
judge 模型。sec 沿用同一个窄搜索空间（只变异 `instructions`），但仍保留
`check_diff` 作为万一手滑的门禁。

**与 ragas 的不同（都是修 bug / 收紧）**：

1. ragas 用 `argmax(losses)` 选最优，但 `MSELoss` 是「越小越好」——方向是反的。
   这里每个 `Loss` 自己声明 `higher_is_better`，由 `best_index()` 统一裁决。
2. ragas 一次变异整组 prompt；这里**每个子代只改一个 prompt key**（轮转），
   归因更清楚——改坏了能定位到具体哪个 prompt。
3. 未实现 cross-over（每对父代多一次 LLM 调用），后续需要再加。

**怎么接指标**（`Metric` 已提供 `prompt_instructions()` / `set_instructions()`）：

```python
seed = metric.prompt_instructions()        # {"statement_prompt": "..."}

async def evaluate_fn(candidate: dict[str, str]) -> float:
    metric.set_instructions(candidate)     # 只改实例，不动类
    report = await evaluate(dataset, [metric], settings=settings, agent=agent)
    return BinaryMetricLoss(metric="accuracy")(predictions(report), gold)

result = await GeneticOptimizer(provider).optimize(
    seed_instructions=seed,
    evaluate_fn=evaluate_fn,
    loss=BinaryMetricLoss(),
    bounds=HarnessBounds(),
)
metric.set_instructions(result.best.instructions)
```

设计文档：docs/notes/SecGoferAgent/rsi/bounds.md
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from sec.llm.calls import CallKind, call_kind
from sec.messages.message import Message
from sec.prompt import SchemaPrompt, from_dict, parse_json
from sec.prompt._util import clip
from sec.rsi.bounds import HarnessBounds, check_diff

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence

    from sec.llm.base import ModelProvider

__all__ = [
    "BinaryMetricLoss",
    "GeneticConfig",
    "GeneticOptimizer",
    "ImprovePrompt",
    "ImprovePromptInput",
    "ImprovePromptOutput",
    "Loss",
    "MSELoss",
    "OptimizationResult",
    "PromptCandidate",
    "TieBreaker",
    "best_index",
    "pareto_frontier",
]


# ── Loss：显式声明方向 ──────────────────────────────────────────


class Loss(Protocol):
    """评估函数。`higher_is_better` 显式声明方向，避免 ragas 那种 argmax/argmin 混淆。"""

    higher_is_better: bool

    def __call__(self, predicted: Sequence[float], actual: Sequence[float]) -> float: ...


@dataclass(frozen=True, slots=True)
class MSELoss:
    """均方误差（**越小越好**）。用于连续分（0~1 的 judge 分）。"""

    reduction: str = "mean"
    higher_is_better: bool = False

    def __call__(self, predicted: Sequence[float], actual: Sequence[float]) -> float:
        if not actual:
            raise ValueError("actual 为空")
        if len(predicted) != len(actual):
            raise ValueError("predicted 与 actual 长度不一致")
        errors = [(p - a) ** 2 for p, a in zip(predicted, actual, strict=True)]
        if self.reduction == "mean":
            return sum(errors) / len(errors)
        if self.reduction == "sum":
            return sum(errors)
        raise ValueError(f"未知 reduction: {self.reduction}")


@dataclass(frozen=True, slots=True)
class BinaryMetricLoss:
    """二值分类的 accuracy / f1（**越大越好**）。用于通过/不通过判定。"""

    metric: str = "accuracy"
    higher_is_better: bool = True

    def __call__(self, predicted: Sequence[float], actual: Sequence[float]) -> float:
        if len(predicted) != len(actual):
            raise ValueError("predicted 与 actual 长度不一致")
        if not actual:
            raise ValueError("actual 为空")
        pairs = list(zip(predicted, actual, strict=True))
        if self.metric == "accuracy":
            hits = sum(1 for p, a in pairs if _bit(p) == _bit(a))
            return hits / len(pairs)
        if self.metric == "f1":
            tp = sum(1 for p, a in pairs if _bit(p) and _bit(a))
            fp = sum(1 for p, a in pairs if _bit(p) and not _bit(a))
            fn = sum(1 for p, a in pairs if not _bit(p) and _bit(a))
            precision = tp / (tp + fp) if tp + fp else 0.0
            recall = tp / (tp + fn) if tp + fn else 0.0
            if not precision + recall:
                return 0.0
            return 2 * precision * recall / (precision + recall)
        raise ValueError(f"未知 metric: {self.metric}")


class TieBreaker(StrEnum):
    """同分时选谁（deepeval 同款三档）。

    | 档 | 选 | 语义 |
    | --- | --- | --- |
    | `PREFER_ROOT` | 下标最小 | 偏祖先 = 「不改就不改」（baseline 通常排最前） |
    | `PREFER_CHILD` | 下标最大 | 偏后代 = 「能改就改」 |
    | `RANDOM` | 随机 | 抽签（需要 `seed`，保证可复现） |
    """

    PREFER_ROOT = "prefer_root"
    PREFER_CHILD = "prefer_child"
    RANDOM = "random"


def best_index(
    loss: Loss,
    values: Sequence[float],
    *,
    tie_tolerance: float = 1e-9,
    policy: TieBreaker = TieBreaker.PREFER_ROOT,
    seed: int = 42,
) -> int:
    """按 loss 自己的方向取最优下标；同分按 `policy` 裁决。

    `tie_tolerance` 让「差 1e-12」不算分出胜负——浮点比较的常识。
    """
    if not values:
        raise ValueError("values 为空")
    better = max if loss.higher_is_better else min
    best_value = better(values)
    tied = [i for i, value in enumerate(values) if abs(value - best_value) <= tie_tolerance]
    if len(tied) == 1:
        return tied[0]
    if policy is TieBreaker.PREFER_ROOT:
        return tied[0]
    if policy is TieBreaker.PREFER_CHILD:
        return tied[-1]
    import random as _random

    return _random.Random(seed).choice(tied)


def pareto_frontier(
    candidates: Mapping[str, Sequence[float]],
    *,
    directions: Sequence[bool] | None = None,
) -> tuple[str, ...]:
    """多目标非支配集（**所有目标默认 maximize**）。

    与 `evaluation/cost.py::pareto_front` 的区别：那个只吃 `CostProfile`（6 维成本），
    这个吃任意 `{候选名: 各指标分数}`，用于 RSI 的多指标选型。

    Args:
        candidates: `{名字: 分数向量}`（长度必须一致）。
        directions: 每个目标是否「越大越好」；`None` = 全部越大越好。

    Returns:
        非支配候选名（按输入顺序）。
    """
    names = list(candidates)
    if not names:
        return ()
    vectors = {name: [float(v) for v in candidates[name]] for name in names}
    width = len(next(iter(vectors.values())))
    if any(len(v) != width for v in vectors.values()):
        raise ValueError("所有候选的分数向量长度必须一致")
    bigger = list(directions) if directions is not None else [True] * width
    if len(bigger) != width:
        raise ValueError("directions 长度必须与分数向量一致")

    def dominates(a: Sequence[float], b: Sequence[float]) -> bool:
        no_worse = all((x >= y) if up else (x <= y) for x, y, up in zip(a, b, bigger, strict=True))
        strictly_better = any(
            (x > y) if up else (x < y) for x, y, up in zip(a, b, bigger, strict=True)
        )
        return no_worse and strictly_better

    return tuple(
        name
        for name in names
        if not any(dominates(vectors[other], vectors[name]) for other in names if other != name)
    )


# ── 候选与结果 ──────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class PromptCandidate:
    """一版候选：`{prompt 名: instruction}`（与 ragas 的 candidate 同形）。

    只有 instructions 可变——别的字段不进入搜索空间。
    """

    instructions: dict[str, str]
    score: float | None = None
    """评估值（语义由 `Loss` 决定）。`None` = 还没评估。"""


@dataclass(frozen=True, slots=True)
class GeneticConfig:
    """搜索配置（默认值 = 小规模、可负担）。"""

    population_size: int = 3
    generations: int = 2
    patience: int = 1

    def __post_init__(self) -> None:
        if self.population_size < 2:
            raise ValueError("population_size must be >= 2")
        if self.generations < 1:
            raise ValueError("generations must be >= 1")


@dataclass(frozen=True, slots=True)
class OptimizationResult:
    """搜索结论。"""

    best: PromptCandidate
    history: tuple[PromptCandidate, ...]
    improved: bool
    generations: int
    reason: str

    def render(self) -> str:
        head = (
            f"最优 score={self.best.score}"
            f"（{self.reason}，{self.generations} 代，{len(self.history)} 个候选）"
        )
        lines = [head]
        for key, text in self.best.instructions.items():
            lines.append(f"  [{key}] {clip(text, 120) or text[:120]}")
        return "\n".join(lines)


# ── 变异提示词 ──────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class ImprovePromptInput:
    key: str
    instruction: str
    feedback: str


@dataclass(frozen=True, slots=True)
class ImprovePromptOutput:
    instruction: str


class ImprovePrompt(SchemaPrompt["ImprovePromptInput", "ImprovePromptOutput"]):
    """按反馈改写**一个** prompt 的 instruction（feedback mutation 的最小版）。"""

    input_model = ImprovePromptInput
    output_model = ImprovePromptOutput
    instruction = (
        "你在改进一段给模型的指令（instruction）。根据 feedback 改写它：\n"
        "1. 保留原意图，只改「判断标准」的表述，不要引入新任务；\n"
        "2. 让标准更可判定（给边界、给反例、去掉含糊词）；\n"
        "3. 不要提到「上文」「示例」「模型」这类元信息；\n"
        "4. 长度不超过原文的两倍。"
    )


# ── 优化器 ──────────────────────────────────────────────────────


class GeneticOptimizer:
    """受约束的指令搜索：种子 + 逐 key 变异 + 选择。

    搜索空间**只有 instructions**（`HarnessBounds.mutable` 里的一个字段）。
    启动前先过 `check_diff(("instructions",))`——若 bounds 不允许改 instructions
    （stage 不够或被 pin 住），直接拒绝，不会偷跑。
    """

    def __init__(
        self,
        provider: ModelProvider | None = None,
        *,
        config: GeneticConfig | None = None,
        mutator: Callable[[str, str, str], Awaitable[str]] | None = None,
    ) -> None:
        self.provider = provider
        self.config = config or GeneticConfig()
        self._mutator = mutator
        self.prompt = ImprovePrompt()

    async def optimize(
        self,
        *,
        seed_instructions: Mapping[str, str],
        evaluate_fn: Callable[[dict[str, str]], Awaitable[float]],
        loss: Loss,
        bounds: HarnessBounds | None = None,
        directions: Sequence[str] = (),
    ) -> OptimizationResult:
        """搜索更好的 instruction 组合。

        Args:
            seed_instructions: 基线 `{prompt 名: instruction}`（通常来自
                `metric.prompt_instructions()`）。会先被评估，保证「不劣于基线」。
            evaluate_fn: `candidate -> score`。调用方负责：把 candidate 装上被测
                对象（`metric.set_instructions(...)`）、跑评估、按 `loss` 算出分数。
            loss: 判定方向（`best_index`）与报告。
            bounds: 实验边界；`None` 表示不做边界检查（脚本 / 临时实验）。
            directions: 每次变异的反馈语（不传则用默认三条）。

        Raises:
            ValueError: `seed_instructions` 为空，或 bounds 不允许改 instructions。
        """
        seed = dict(seed_instructions)
        if not seed:
            raise ValueError(
                "seed_instructions 为空：该指标没有可优化的 prompt 对象"
                "（直接拼字符串调 ask 的指标需要先迁到 SchemaPrompt）"
            )
        if bounds is not None:
            verdict = check_diff(("instructions",), bounds=bounds)
            if not verdict.accepted:
                raise ValueError(f"bounds 不允许优化 instructions: {verdict.reason}")

        cfg = self.config
        keys = list(seed)
        hints = tuple(directions) or (
            "让判断标准更具体：列出必须满足的 2~3 条硬条件",
            "给边界情况一个明确反例（什么情况下应判否）",
            "去掉含糊词（如「大致」「合理」），换成可核对的条件",
        )

        history: list[PromptCandidate] = []
        baseline = PromptCandidate(seed, await evaluate_fn(seed))
        history.append(baseline)
        best = baseline
        stale = 0
        generation = 0

        for generation in range(1, cfg.generations + 1):
            children: list[PromptCandidate] = []
            for index in range(cfg.population_size - 1):
                key = keys[index % len(keys)]
                mutated = await self._mutate(best.instructions, key, hints[index % len(hints)])
                if mutated is None:
                    continue
                candidate = PromptCandidate(mutated, await evaluate_fn(mutated))
                children.append(candidate)
                history.append(candidate)

            if not children:
                return OptimizationResult(
                    best=best,
                    history=tuple(history),
                    improved=False,
                    generations=generation,
                    reason="LLM 没给出任何新指令",
                )

            ranked = [best, *children]
            scores = [float(c.score) for c in ranked if c.score is not None]
            winner = ranked[best_index(loss, scores)] if len(scores) == len(ranked) else best
            if _is_better(loss, winner.score, best.score):
                best = winner
                stale = 0
            else:
                stale += 1
                if stale >= cfg.patience:
                    return OptimizationResult(
                        best=best,
                        history=tuple(history),
                        improved=_is_better(loss, best.score, baseline.score),
                        generations=generation,
                        reason=f"连续 {stale} 代无改进，提前停止",
                    )

        return OptimizationResult(
            best=best,
            history=tuple(history),
            improved=_is_better(loss, best.score, baseline.score),
            generations=generation,
            reason="达到代数上限",
        )

    async def _mutate(
        self,
        current: dict[str, str],
        key: str,
        feedback: str,
    ) -> dict[str, str] | None:
        """只改 `key` 一个 prompt；没改出来（或改回原文）返回 `None`。"""
        if self._mutator is not None:
            new_text = await self._mutator(key, current[key], feedback)
        else:
            new_text = await self._ask(key, current[key], feedback)
        new_text = (new_text or "").strip()
        if not new_text or new_text == current[key].strip():
            return None
        return {**current, key: new_text}

    async def _ask(self, key: str, instruction: str, feedback: str) -> str:
        if self.provider is None:
            raise ValueError("GeneticOptimizer 需要 provider 或 mutator 之一")
        prompt = self.prompt.to_string(
            ImprovePromptInput(key=key, instruction=instruction, feedback=feedback)
        )
        with call_kind(CallKind.EVALUATION_OPTIMIZE):
            response = await self.provider.complete([Message.user(prompt)])
        data = parse_json(response.text or "")
        if data is None:
            return ""
        try:
            return from_dict(ImprovePromptOutput, data).instruction
        except Exception:  # noqa: BLE001 — 脏输出当作「没变异」
            return ""


# ── 内部 ────────────────────────────────────────────────────────


def _bit(value: float) -> int:
    return 1 if float(value) >= 0.5 else 0


def _is_better(loss: Loss, candidate: float | None, current: float | None) -> bool:
    if candidate is None:
        return False
    if current is None:
        return True
    return candidate > current if loss.higher_is_better else candidate < current
