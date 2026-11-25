"""逐单元、逐维度打分（`GoalAccuracyComposite` 用）。

一个交互单元（`units.Unit`）= 一次用户请求 + 它后面的全部动作。逐单元打分再平均，
才能回答「**哪一轮**搞砸了」，而不是只给整段会话一个分。

一个单元可以评**多个维度**（例如 goal 达成度 + plan 质量），单元分 = 各维度均值。
deepeval `GoalAccuracyMetric` 是「先各维度跨单元平均，再把两个平均值平均」，
单元数相同时与「逐单元平均再跨单元平均」等价（见 `GoalAccuracyComposite` 的测试）。

两条后端：

| 后端 | 每个单元 | 判据来源 |
| --- | --- | --- |
| LLM（`LLMJudge` / `hybrid` 回落） | 每维一次 `ask` | `Dimension.llm_prompt` |
| Jev（`JevJudge` / `hybrid` 主路） | 一次 `decide` 问全部维度 | `judge_instruction` + `levels` |

模型输出约定（与 deepeval `templates/*.txt` 一致）：

```json
{"score": 0.75, "reason": "目标基本达成，但漏了到账时间"}
```
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass

from sec.evaluation.metrics._llm import ask
from sec.evaluation.units import Unit
from sec.llm.judge import LLMJudge
from sec.prompt import from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.llm.base import ModelProvider
    from sec.llm.judge import Judge

__all__ = ["Dimension", "ScoreOut", "UnitScore", "mean_score", "score_units"]


@dataclass
class ScoreOut:
    """模型返回：分数 + 一句理由。"""

    score: float
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Dimension:
    """一个打分维度：LLM 走完整提示词，Jev 走一句判据 + 有序档位。"""

    name: str
    """维度名（进 `traces` 用，如 `"goal"` / `"plan"`）。"""

    llm_prompt: t.Callable[[Unit], str]
    """渲染该维度的完整提示词（LLM 路径，每个单元现渲染）。"""

    judge_instruction: str
    """Jev 路径的一句话判据（译自上游 `_experimental_system_one_*_score`）。"""

    levels: tuple[str, ...]
    """Jev 路径的有序档位（从低到高，2~10 档）。"""


@dataclass(frozen=True, slots=True)
class UnitScore:
    """一个单元的评分结果（进 `traces` 用，便于定位到具体哪一轮）。"""

    goal: str
    scores: dict[str, float]
    reasons: dict[str, str]

    @property
    def score(self) -> float:
        """单元分 = 各维度均值（维度为空时 0.0，调用方不应构造空维度）。"""
        return sum(self.scores.values()) / len(self.scores) if self.scores else 0.0


async def score_units(
    provider: ModelProvider,
    units: tuple[Unit, ...],
    dimensions: tuple[Dimension, ...],
    *,
    judge: Judge | None = None,
) -> tuple[UnitScore, ...]:
    """逐单元逐维度打分；**解析失败直接抛**（由调用方记 `error`）。

    `judge` 为 `None` 或 `LLMJudge` → 走 LLM 路径；其余（`JevJudge` / `FallbackJudge`）
    → 走 `decide`。**判定后端必须真的被用到**：构造时传 Jev、这里仍调 LLM 是静默失效。
    """
    if judge is not None and not isinstance(judge, LLMJudge):
        return await _score_by_judge(judge, units, dimensions)
    return await _score_by_llm(provider, units, dimensions)


async def _score_by_llm(
    provider: ModelProvider,
    units: tuple[Unit, ...],
    dimensions: tuple[Dimension, ...],
) -> tuple[UnitScore, ...]:
    out: list[UnitScore] = []
    for unit in units:
        scores: dict[str, float] = {}
        reasons: dict[str, str] = {}
        for dim in dimensions:
            raw = await ask(provider, dim.llm_prompt(unit))
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"单元打分输出不是合法 JSON：{str(raw)[:60]!r}")
            parsed = from_dict(ScoreOut, data)
            scores[dim.name] = min(1.0, max(0.0, float(parsed.score)))
            reasons[dim.name] = parsed.reason
        out.append(UnitScore(goal=unit.goal, scores=scores, reasons=reasons))
    return tuple(out)


async def _score_by_judge(
    judge: Judge,
    units: tuple[Unit, ...],
    dimensions: tuple[Dimension, ...],
) -> tuple[UnitScore, ...]:
    out: list[UnitScore] = []
    for unit in units:
        state = {"task": unit.goal, "steps_taken": list(unit.steps)}
        questions = {
            dim.name: {
                "type": "score",
                "instructions": dim.judge_instruction,
                "criteria": list(dim.levels),
            }
            for dim in dimensions
        }
        answers = await judge.decide(state, questions)
        scores: dict[str, float] = {}
        for dim in dimensions:
            entry = answers.get(dim.name)
            if entry is None:
                # 缺答案 ≠ 低分：以前 `answers.get(...)` 取到 None 会被读成 0
                raise ValueError(f"Jev 打分缺 {dim.name} 维度：{sorted(answers)}")
            span = len(dim.levels) - 1
            scores[dim.name] = min(1.0, max(0.0, float(entry["score"]) / span))
        out.append(UnitScore(goal=unit.goal, scores=scores, reasons={}))
    return tuple(out)


def mean_score(scores: tuple[UnitScore, ...]) -> float:
    """跨单元平均（没有单元时返回 0.0，调用方应先判空）。"""
    return sum(s.score for s in scores) / len(scores) if scores else 0.0
