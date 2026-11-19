"""JevEval：多个决策点 → **加权平均**，只用 Jev（不建也不调 LLM）。

与 `GEval` 的分工（[[evaluation/开发排期]] §一 M）：

| | GEval | JevEval |
| --- | --- | --- |
| 判定结构 | criteria + steps → 一次 CoT 打分 | 3~8 个独立决策点（带 `weight`）→ 加权平均 |
| 输出 | `0~1` | `0~1` + **`confidence`** + **`score_breakdown`** |
| 后端 | LLM | **只 Jev**（标定概率，无生成文本） |
| 可解释性 | 一段 reason | 逐决策点的 outcome |

三个 Jev 原语（`noul` / `score` / `choice`）映射到 `[0,1]` 后加权平均：

```python
JevEval(
    name="refund_answer_quality",
    judge=jev_judge,                      # 必须是 JevJudge（纯 Jev 语义）
    questions=[
        Noul("回答是否说明了退款条件？", weight=2),
        Score("语气是否专业？", criteria=("生硬", "一般", "专业"), weight=1),
        Choice("是否转人工？", criteria={"self": "自己答", "handoff": "转人工"}, weight=0),
    ],
)
```

`applicable=False` 的决策点**自动不计权**（比「算 0 分」合理）。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 M5）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sec.config.settings import Settings
    from sec.llm.judge import Judge

__all__ = ["Choice", "JevEval", "Noul", "QuestionOutcome", "Score"]

EMPTY_SCORE = 0.0


@dataclass(frozen=True, slots=True)
class Noul:
    """是/否决策点，得分 = `P(yes)`。"""

    instructions: str
    weight: float = 1.0
    criteria: dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class Score:
    """有序分级，得分 = 概率加权位置归一化到 `[0,1]`。"""

    instructions: str
    criteria: Sequence[str]
    weight: float = 1.0


@dataclass(frozen=True, slots=True)
class Choice:
    """N 选 1，得分 = 选中项对应的 `value`（默认第一个是 1.0，最后一个是 0.0）。"""

    instructions: str
    criteria: dict[str, str]
    weight: float = 1.0
    values: dict[str, float] | None = None


@dataclass(frozen=True, slots=True)
class QuestionOutcome:
    """一个决策点的结果。"""

    question: str
    kind: str
    value: float | None
    weight: float
    applicable: bool = True
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class JevEval(Metric):
    """多决策点加权平均（纯 Jev）。"""

    name: str
    judge: Judge
    questions: tuple[Noul | Score | Choice, ...]
    threshold: float = 0.5

    def __init__(
        self,
        name: str,
        questions: Sequence[Noul | Score | Choice],
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        threshold: float | None = None,
        strict_mode: bool = False,
    ) -> None:
        if not questions:
            raise ValueError("JevEval 至少要有一个 question")
        _, judge = judge_and_provider(
            None,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode or "system_one",  # JevEval 纯 Jev，没得选
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "judge", judge)
        object.__setattr__(self, "questions", tuple(questions))
        object.__setattr__(self, "threshold", 0.5 if threshold is None else threshold)
        # 显式传了算配；0.5 是通用默认，没传就不算「已判定」
        object.__setattr__(self, "threshold_explicit", threshold is not None)
        object.__setattr__(self, "strict_mode", strict_mode)

    async def ascore(self, **columns: Any) -> MetricResult:
        """一次 `decide()` 问全部决策点，再按 `weight` 加权平均。"""
        state = {k: v for k, v in columns.items() if v is not None}
        asked: dict[str, dict[str, Any]] = {}
        for index, question in enumerate(self.questions):
            asked[f"q{index}"] = _to_jev_question(question)

        answers = await self.judge.decide(state, asked)

        outcomes: list[QuestionOutcome] = []
        for index, question in enumerate(self.questions):
            answer = answers.get(f"q{index}") or {}
            outcomes.append(_outcome(question, question.instructions, answer))

        value = _aggregate(outcomes, strict=self.strict_mode)
        confidence = _confidence(outcomes)
        return self._result(
            value,
            reason=_reason(outcomes),
            confidence=confidence,
            score_breakdown=tuple(
                {
                    "question": outcome.question,
                    "kind": outcome.kind,
                    "value": outcome.value,
                    "weight": outcome.weight,
                    "applicable": outcome.applicable,
                }
                for outcome in outcomes
            ),
        )


def _to_jev_question(question: Noul | Score | Choice) -> dict[str, Any]:
    if isinstance(question, Noul):
        payload: dict[str, Any] = {"type": "noul", "instructions": question.instructions}
        if question.criteria:
            payload["criteria"] = question.criteria
        return payload
    if isinstance(question, Score):
        return {
            "type": "score",
            "instructions": question.instructions,
            "criteria": list(question.criteria),
        }
    return {
        "type": "choice",
        "instructions": question.instructions,
        "criteria": dict(question.criteria),
    }


def _outcome(question: Noul | Score | Choice, name: str, answer: dict[str, Any]) -> QuestionOutcome:
    kind = answer.get("type") or _kind_of(question)
    if kind == "noul":
        raw = answer.get("noul")
        value = None if raw is None else float(raw)
        return QuestionOutcome(name, "noul", value, question.weight, _applicable(answer, raw))
    if kind == "score":
        raw = answer.get("score")
        total = len(question.criteria) if isinstance(question, Score) else 1
        value = None if raw is None else _normalize_score(float(raw), total)
        return QuestionOutcome(name, "score", value, question.weight, _applicable(answer, raw))
    label = answer.get("choice")
    criteria = question.criteria if isinstance(question, Choice) else {}
    values = (
        question.values
        if isinstance(question, Choice) and question.values
        else _default_values(criteria)
    )
    value = None if label is None else float(values.get(str(label), EMPTY_SCORE))
    return QuestionOutcome(name, "choice", value, question.weight, _applicable(answer, label))


def _kind_of(question: Noul | Score | Choice) -> str:
    if isinstance(question, Noul):
        return "noul"
    if isinstance(question, Score):
        return "score"
    return "choice"


def _applicable(answer: dict[str, Any], raw: Any) -> bool:
    if "applicable" in answer:
        return bool(answer["applicable"])
    return raw is not None


def _default_values(criteria: dict[str, str]) -> dict[str, float]:
    """没给 `values` 时：第一个选项 1.0，最后一个 0.0，中间线性。"""
    labels = list(criteria)
    if not labels:
        return {}
    if len(labels) == 1:
        return {labels[0]: 1.0}
    step = 1.0 / (len(labels) - 1)
    return {label: round(1.0 - index * step, 6) for index, label in enumerate(labels)}


def _normalize_score(raw: float, levels: int) -> float:
    if levels <= 1:
        return 1.0 if raw > 0 else 0.0
    return max(0.0, min(1.0, raw / (levels - 1)))


def _aggregate(outcomes: Sequence[QuestionOutcome], *, strict: bool) -> float:
    """加权平均；`strict` 时「全过才 1.0」（与 deepeval `aggregate_strict` 同义）。"""
    applicable = [o for o in outcomes if o.applicable and o.value is not None]
    if not applicable:
        return EMPTY_SCORE
    if strict:
        return 1.0 if all((o.value or 0.0) >= 0.5 for o in applicable) else 0.0
    total_weight = sum(o.weight for o in applicable)
    if total_weight <= 0:
        return EMPTY_SCORE
    return sum(o.weight * (o.value or 0.0) for o in applicable) / total_weight


def _confidence(outcomes: Sequence[QuestionOutcome]) -> float | None:
    """Jev 给出的置信度（没有就返回 `None`，不假装有）。"""
    values = [o.confidence for o in outcomes if o.confidence is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 3)


def _reason(outcomes: Sequence[QuestionOutcome]) -> str:
    """**确定性理由**：由各决策点的答案拼出来，不让模型自由生成。"""
    parts = []
    for outcome in outcomes:
        if not outcome.applicable:
            parts.append(f"{outcome.question}：不适用")
            continue
        value = outcome.value if outcome.value is not None else 0.0
        parts.append(f"{outcome.question}：{value:.2f}")
    return "；".join(parts)
