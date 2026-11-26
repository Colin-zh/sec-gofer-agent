"""TurnContextRelevancy：逐窗口判「检索 statement 与用户消息是否相关」（对齐 deepeval）。

输入：`turns`（只要有 `retrieval_context`，**不需要金标**）。

```text
窗口内逐条 context 各 1 次：抽 statement，判「与窗口内 user 消息是否相关」→ yes/no
窗口分 = yes 的 statement ÷ statement 总数；会话分 = 窗口均值
```

与上游唯一差异：窗口内没有 `retrieval_context`（或抽不出 statement）→ 跳过该窗口；
全跳过 → `skipped`（上游给 1.0）。
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.collections._turn_window import (
    TurnWindowMetric,
    WindowOutcome,
)
from sec.evaluation.metrics.collections.context_recall.metric import split_sentences
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.evaluation.units import Window
from sec.llm.judge import LLMJudge
from sec.prompt import PromptDoc, from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.llm.judge import EvalModeName, SystemOneProvider

__all__ = ["TurnContextRelevancy"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


@dataclass
class _Verdict:
    statement: str = ""
    verdict: str = ""
    reason: str = ""


@dataclass
class _VerdictsOut:
    verdicts: list[_Verdict] = field(default_factory=list)


@dataclass
class _ReasonOut:
    reason: str = ""


class TurnContextRelevancy(TurnWindowMetric):
    """多轮上下文相关性：每个窗口里，检索内容与用户消息相关到什么程度。

    解决什么问题：**多轮 RAG 里每轮的检索干不干净**（不需要金标）。逐条 context 拆 statement
    再算 yes 占比，所以噪声会被直接算进分母。

    Steps:

    1. 切交互单元 → 每个单元一个窗口（证据累积）
    2. 窗口内**逐条 context** 各 1 次：抽 statement + 判是否与 user 消息相关（`yes/no`）
    3. 窗口分 = `yes ÷ statement 数`；会话分 = 窗口均值；每窗口 reason + 末尾整体 reason

    调用次数 = **（窗口内 context 数之和）+ 窗口数（reason）+ 1**。

    Usage:

    ```python
    from sec.evaluation import ConversationalTestCase, Turn
    from sec.evaluation.metrics import TurnContextRelevancy
    from sec.llm.providers import resolve_provider

    case = ConversationalTestCase(
        turns=(
            Turn(role="user", content="退款要多久？"),
            Turn(
                role="assistant",
                content="3 个工作日原路退回。",
                retrieval_context=("退款将在 3 个工作日内原路退回。", "会员积分规则。"),
            ),
        )
    )
    provider = resolve_provider()
    metric = TurnContextRelevancy(llm_provider=provider)
    result = await metric.ascore(case.turns)
    print(result.value, result.traces["windows"])     # 噪声占 1/2 → 约 0.5
    ```

    Attributes:

    - `window_size`：窗口覆盖多少个交互单元，默认 10
    - `include_reason`：是否写窗口/整体 reason，默认 `True`
    - `verdicts_prompt` / `reason_prompt` / `final_reason_prompt` / `score_prompt`：四份提示词
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 切不出交互单元 | `skipped` |
    | 所有窗口都没有 `retrieval_context` / 抽不出 statement | `skipped`（上游给 1.0） |
    | verdict 非法 / 非 JSON | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        window_size: int = 10,
        include_reason: bool = True,
        name: str = "turn_context_relevancy",
        threshold: float | None = None,
    ) -> None:
        """初始化多轮上下文相关性指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `window_size`：窗口覆盖多少个交互单元，默认 10
        - `include_reason`：是否写窗口 / 整体 reason，默认 `True`（关掉省调用）
        - `name`：报告里的指标名，默认 `"turn_context_relevancy"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`window_size < 1`
        """
        super().__init__(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            window_size=window_size,
            include_reason=include_reason,
            name=name,
            threshold=threshold,
        )
        self.verdicts_prompt = PromptDoc.load("verdicts", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("reason", base=_PROMPTS)
        self.final_reason_prompt = PromptDoc.load("final_reason", base=_PROMPTS)
        self.score_prompt = PromptDoc.load("system_one_verdict", base=_PROMPTS)

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        return await self._aggregate(turns, label="上下文相关性")

    async def _window_score(self, window: Window, **ctx: t.Any) -> WindowOutcome:
        del ctx
        if not window.contexts:
            return WindowOutcome(None)
        statements: list[str] = []
        verdicts: list[str] = []
        reasons: list[str] = []
        for context in window.contexts:
            s, v, r = await self._context_verdicts(window.user_content, context)
            statements.extend(s)
            verdicts.extend(v)
            reasons.extend(r)
        if not statements:
            return WindowOutcome(None)
        passed = sum(1 for v in verdicts if v == "yes")
        score = passed / len(verdicts)
        reason = ""
        if self.include_reason:
            reason = await self._reason(window.user_content, score, statements, verdicts, reasons)
        return WindowOutcome(
            score,
            reason,
            {
                "statements": tuple(statements),
                "verdicts": tuple(verdicts),
                "verdict_reasons": tuple(reasons),
            },
        )

    async def _context_verdicts(
        self, user_content: str, context: str
    ) -> tuple[list[str], list[str], list[str]]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    input=user_content or "（无）", context=context, output=_VerdictsOut
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"上下文相关性判定输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_VerdictsOut, data).verdicts
            return (
                [item.statement for item in items],
                [_normalize(item.verdict) for item in items],
                [item.reason for item in items],
            )

        sentences = split_sentences(context)
        questions = {
            f"s{i}": {
                "type": "noul",
                "instructions": self.score_prompt.body,
                "criteria": {"true": "与用户消息相关", "false": "与用户消息无关"},
            }
            for i in range(len(sentences))
        }
        answers = await self.judge.decide(
            {"user_message": user_content, "statements": sentences}, questions
        )
        verdicts, reasons = [], []
        for i in range(len(sentences)):
            entry = answers.get(f"s{i}")
            if entry is None:
                raise ValueError(f"Jev 判定结果缺 s{i}：{sorted(answers)}")
            verdicts.append("yes" if float(entry["noul"]) >= 0.5 else "no")
            reasons.append("")
        return sentences, verdicts, reasons

    async def _reason(
        self,
        user_content: str,
        score: float,
        statements: list[str],
        verdicts: list[str],
        reasons: list[str],
    ) -> str:
        relevant = tuple(s for s, v in zip(statements, verdicts, strict=False) if v == "yes")
        irrelevant = tuple(r for v, r in zip(verdicts, reasons, strict=False) if v == "no")
        try:
            raw = await ask(
                self.llm_provider,
                self.reason_prompt.render(
                    score=f"{score:.2f}",
                    input=user_content or "（无）",
                    irrelevant_statements="\n".join(f"- {r}" for r in irrelevant[:5]) or "（无）",
                    relevant_statements="\n".join(f"- {s}" for s in relevant[:5]) or "（无）",
                    output=_ReasonOut,
                ),
            )
        except Exception:  # noqa: BLE001 — reason 失败不影响分数
            return _fallback_reason(score, relevant, irrelevant)
        data = parse_json(raw)
        if data is None:
            return _fallback_reason(score, relevant, irrelevant)
        return from_dict(_ReasonOut, data).reason


def _fallback_reason(score: float, relevant: tuple[str, ...], irrelevant: tuple[str, ...]) -> str:
    return f"得分 {score:.2f}：{len(relevant)}/{len(relevant) + len(irrelevant)} 条 statement 相关"


def _normalize(verdict: str) -> str:
    value = (verdict or "").strip().lower()
    if value not in ("yes", "no"):
        raise ValueError(f"verdict 只能是 'yes' / 'no'，收到 {verdict!r}")
    return value
