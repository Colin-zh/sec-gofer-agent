"""逐单元打分（`GoalAccuracyByUnit` / `PlanQuality` 共用）。

一个交互单元（`units.Unit`）= 一次用户请求 + 它后面的全部动作。逐单元打分再平均，
才能回答「**哪一轮**搞砸了」，而不是只给整段会话一个分。

模型输出约定（与 deepeval / `templates/*.txt` 一致）：

```json
{"score": 0.75, "reason": "目标基本达成，但漏了到账时间"}
```
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass

from sec.evaluation.metrics._llm import ask
from sec.evaluation.units import Unit
from sec.prompt import from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.llm.base import ModelProvider

__all__ = ["ScoreOut", "UnitScore", "score_units"]


@dataclass
class ScoreOut:
    """模型返回：分数 + 一句理由。"""

    score: float
    reason: str = ""


@dataclass(frozen=True, slots=True)
class UnitScore:
    """一个单元的评分结果（进 `traces` 用，便于定位到具体哪一轮）。"""

    goal: str
    score: float
    reason: str


async def score_units(
    provider: ModelProvider,
    units: tuple[Unit, ...],
    prompt_of: t.Callable[[Unit], str],
) -> tuple[UnitScore, ...]:
    """对每个单元调一次模型打分；**解析失败直接抛**（由 `_score` 记 `error`）。"""
    out: list[UnitScore] = []
    for unit in units:
        raw = await ask(provider, prompt_of(unit))
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"单元打分输出不是合法 JSON：{str(raw)[:60]!r}")
        parsed = from_dict(ScoreOut, data)
        out.append(
            UnitScore(
                goal=unit.goal,
                score=max(0.0, min(1.0, float(parsed.score))),
                reason=parsed.reason,
            )
        )
    return tuple(out)


def mean_score(scores: tuple[UnitScore, ...]) -> float:
    """跨单元平均（没有单元时返回 0.0，调用方应先判空）。"""
    return sum(s.score for s in scores) / len(scores) if scores else 0.0
