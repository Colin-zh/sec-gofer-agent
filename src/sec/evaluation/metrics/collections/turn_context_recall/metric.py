"""TurnContextRecall：逐窗口判「金标句子能否归因到窗口内检索内容」（对齐 deepeval）。

输入：`turns` + **`expected_outcome`（会话级金标）**。

```text
窗口内一次调用：expected_outcome 的每句 → 能否归因到「窗口累积的 retrieval_context」→ yes/no
窗口分 = yes 句数 ÷ 句数；会话分 = 窗口均值
```

**官方设计**：`expected_outcome` 是**整段会话**的金标，每个窗口都对它判一遍（原文：*"whether the
retrieval context contains sufficient information to support the expected outcome throughout a
conversation"*）。所以早期窗口证据少、recall 天然偏低是**预期行为**——它衡量的是「每轮检索对
会话总目标的覆盖率」，不是「这一轮的召回」。

与上游唯一差异：窗口内没有 `retrieval_context` → 跳过该窗口；全跳过 → `skipped`（上游给 1.0）。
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

__all__ = ["TurnContextRecall"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


@dataclass
class _Verdict:
    reason: str = ""
    verdict: str = ""


@dataclass
class _VerdictsOut:
    verdicts: list[_Verdict] = field(default_factory=list)


@dataclass
class _ReasonOut:
    reason: str = ""


class TurnContextRecall(TurnWindowMetric):
    """多轮上下文召回：每个窗口里，会话金标的句子有多少能在窗口证据里找到。

    解决什么问题：**多轮 RAG 里金标要的信息有没有被检索到**。分母是**金标句子数**，
    按窗口累积证据判定，再取均值。

    Steps:

    1. 切交互单元 → 每个单元一个窗口（证据累积）
    2. 窗口内**一次**调用：`expected_outcome` 逐句判能否归因到窗口证据（`yes/no` + reason）
    3. 窗口分 = `yes ÷ 句数`；会话分 = 窗口均值；每窗口写 reason，末尾写整体 reason

    调用次数 = **2 × 窗口数 + 1**。

    Usage:

    ```python
    from sec.evaluation import ConversationalTestCase, Turn
    from sec.evaluation.metrics import TurnContextRecall
    from sec.llm.providers import resolve_provider

    case = ConversationalTestCase(
        turns=(
            Turn(role="user", content="退款要多久？运费谁出？"),
            Turn(
                role="assistant",
                content="3 个工作日原路退回；运费买家承担。",
                retrieval_context=("退款将在 3 个工作日内原路退回。",),
            ),
        )
    )
    provider = resolve_provider()
    metric = TurnContextRecall(llm_provider=provider)
    result = await metric.ascore(case.turns, expected_outcome="退款 3 个工作日退回。运费买家承担。")
    print(result.value, result.traces["windows"])     # 运费那句没检索到 → 0.5
    ```

    Attributes:

    - `window_size`：窗口覆盖多少个交互单元，默认 10
    - `include_reason`：是否写窗口/整体 reason，默认 `True`
    - `verdicts_prompt` / `reason_prompt` / `final_reason_prompt` / `score_prompt`：四份提示词
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺 `expected_outcome` / 切不出交互单元 | `skipped` |
    | 所有窗口都没有 `retrieval_context` | `skipped`（上游给 1.0） |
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
        name: str = "turn_context_recall",
        threshold: float | None = None,
    ) -> None:
        """初始化多轮上下文召回指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `window_size`：窗口覆盖多少个交互单元，默认 10
        - `include_reason`：是否写窗口 / 整体 reason，默认 `True`（关掉省调用）
        - `name`：报告里的指标名，默认 `"turn_context_recall"`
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

    async def ascore(
        self, turns: tuple[Turn, ...], expected_outcome: str | None = None
    ) -> MetricResult:
        if not expected_outcome:
            return self._result(
                0.0, reason="缺 expected_outcome（会话级金标），不适用", status="skipped"
            )
        return await self._aggregate(turns, label="上下文召回", expected_outcome=expected_outcome)

    async def _window_score(self, window: Window, **ctx: t.Any) -> WindowOutcome:
        expected = str(ctx["expected_outcome"])
        if not window.contexts:
            return WindowOutcome(None)
        contexts = list(window.contexts)
        sentences, verdicts, reasons = await self._verdicts(expected, contexts)
        if not sentences:
            return WindowOutcome(None)
        passed = sum(1 for v in verdicts if v == "yes")
        score = passed / len(verdicts)
        reason = ""
        if self.include_reason:
            reason = await self._reason(score, expected, verdicts, reasons)
        return WindowOutcome(
            score,
            reason,
            {
                "sentences": tuple(sentences),
                "verdicts": tuple(verdicts),
                "verdict_reasons": tuple(reasons),
            },
        )

    async def _verdicts(
        self, expected: str, contexts: list[str]
    ) -> tuple[list[str], list[str], list[str]]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    expected_outcome=expected,
                    contexts="\n".join(f"[{i + 1}] {c}" for i, c in enumerate(contexts)),
                    output=_VerdictsOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"上下文召回判定输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_VerdictsOut, data).verdicts
            # 句子由模型自己拆，我们只校验 verdict 合法性
            sentences = [f"s{i}" for i in range(len(items))]
            return (
                sentences,
                [_normalize(item.verdict) for item in items],
                [item.reason for item in items],
            )

        sentences = split_sentences(expected)
        questions = {
            f"s{i}": {
                "type": "noul",
                "instructions": self.score_prompt.body,
                "criteria": {"true": "能归因到检索内容", "false": "找不到支撑"},
            }
            for i in range(len(sentences))
        }
        answers = await self.judge.decide(
            {"sentence": sentences, "retrieval_context": contexts}, questions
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
        self, score: float, expected: str, verdicts: list[str], reasons: list[str]
    ) -> str:
        supportive = tuple(r for v, r in zip(verdicts, reasons, strict=False) if v == "yes")
        unsupportive = tuple(r for v, r in zip(verdicts, reasons, strict=False) if v == "no")
        try:
            raw = await ask(
                self.llm_provider,
                self.reason_prompt.render(
                    score=f"{score:.2f}",
                    expected_outcome=expected,
                    supportive_reasons="\n".join(f"- {r}" for r in supportive[:5]) or "（无）",
                    unsupportive_reasons="\n".join(f"- {r}" for r in unsupportive[:5]) or "（无）",
                    output=_ReasonOut,
                ),
            )
        except Exception:  # noqa: BLE001 — reason 失败不影响分数
            return _fallback_reason(score, verdicts)
        data = parse_json(raw)
        if data is None:
            return _fallback_reason(score, verdicts)
        return from_dict(_ReasonOut, data).reason


def _fallback_reason(score: float, verdicts: list[str]) -> str:
    return f"得分 {score:.2f}：{sum(1 for v in verdicts if v == 'yes')}/{len(verdicts)} 句能归因"


def _normalize(verdict: str) -> str:
    value = (verdict or "").strip().lower()
    if value not in ("yes", "no"):
        raise ValueError(f"verdict 只能是 'yes' / 'no'，收到 {verdict!r}")
    return value
