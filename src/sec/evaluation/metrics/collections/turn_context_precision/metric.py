"""TurnContextPrecision：逐窗口判「检索 node 有没有排在相关之前」（对齐 deepeval）。

输入：`turns`（每轮可带 `Turn.retrieval_context`）+ **`expected_outcome`（会话级金标）**。

```text
窗口内一次批量判定：每条 node 对「得出 expected_outcome」是否沾边有用 → yes/no
窗口分 = AP（weighted precision@k，与单轮 ContextualPrecisionMetric 同公式）
会话分 = 窗口均值
```

判据对象是**整段会话的 `expected_outcome`**（官方文档原文：*"determine if it was useful in arriving
at the expected outcome"*）。注意上游 prompt 里仍写着 "assistant output" —— 那是从单轮版
`ContextualPrecisionMetric` 拷贝时的**措辞残留**，不是口径不同；我们**照抄字面**（含这个标签），
以保证与 deepeval 的判定输入完全一致。

与上游唯一差异：窗口内没有 `retrieval_context` → **跳过该窗口**；全跳过 → `skipped`
（上游给 1.0）。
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
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.evaluation.units import Window
from sec.llm.judge import LLMJudge
from sec.prompt import PromptDoc, from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.llm.judge import EvalModeName, SystemOneProvider

__all__ = ["TurnContextPrecision"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


def _ap(node_verdicts: list[int]) -> float:
    """weighted precision@k（与单轮 ContextualPrecisionMetric 同一个公式）。"""
    relevant = 0
    total = 0.0
    for k, is_rel in enumerate(node_verdicts, start=1):
        if is_rel:
            relevant += 1
            total += relevant / k
    return 0.0 if relevant == 0 else total / relevant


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


class TurnContextPrecision(TurnWindowMetric):
    """多轮上下文精确率：每个窗口里，相关 node 是否排在无关 node 之前。

    解决什么问题：**多轮 RAG 里检索排序好不好**。每轮各自检索，所以按滑动窗口累积证据、
    逐窗口算 AP，再取均值——这样能定位「第几轮开始检索乱」。

    Steps:

    1. 切交互单元 → 每个单元一个窗口（`window_size=10`，证据累积）
    2. 窗口内**一次**批量判定：每条 node 对得出 `expected_outcome` 是否沾边有用（`yes/no`）
    3. 窗口分 = **AP**；会话分 = 窗口均值；每窗口写一句 reason，末尾再写一段整体 reason

    调用次数 = **2 × 窗口数 + 1**（判定 + 窗口 reason，末尾 1 次 final reason）。

    Usage:

    ```python
    from sec.evaluation import ConversationalTestCase, Turn
    from sec.evaluation.metrics import TurnContextPrecision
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
    metric = TurnContextPrecision(llm_provider=provider)
    result = await metric.ascore(case.turns, expected_outcome="退款 3 个工作日原路退回。")
    print(result.value, result.traces["windows"])     # 相关排第 1 → AP 1.0
    ```

    Attributes:

    - `window_size`：窗口覆盖多少个交互单元，默认 10
    - `include_reason`：是否写窗口/整体 reason，默认 `True`（关掉省 2 次调用/窗口）
    - `verdicts_prompt` / `reason_prompt` / `final_reason_prompt` / `score_prompt`：四份提示词
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺 `expected_outcome` / 切不出交互单元 | `skipped` |
    | 所有窗口都没有 `retrieval_context` | `skipped`（上游给 1.0） |
    | verdict 数量与 node 数不符 / verdict 非法 / 非 JSON | `error` |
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
        name: str = "turn_context_precision",
        threshold: float | None = None,
    ) -> None:
        """初始化多轮上下文精确率指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `window_size`：窗口覆盖多少个交互单元，默认 10
        - `include_reason`：是否写窗口 / 整体 reason，默认 `True`（关掉省调用）
        - `name`：报告里的指标名，默认 `"turn_context_precision"`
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
        return await self._aggregate(turns, label="上下文精确率", expected_outcome=expected_outcome)

    async def _window_score(self, window: Window, **ctx: t.Any) -> WindowOutcome:
        expected = str(ctx["expected_outcome"])
        if not window.contexts:
            return WindowOutcome(None)
        contexts = list(window.contexts)
        verdicts, reasons = await self._verdicts(window.user_content, expected, contexts)
        if len(verdicts) != len(contexts):
            raise ValueError(f"verdict 数量 {len(verdicts)} 与 node 数 {len(contexts)} 不一致")
        score = _ap([1 if v == "yes" else 0 for v in verdicts])
        reason = ""
        if self.include_reason:
            reason = await self._reason(window.user_content, score, contexts, verdicts, reasons)
        return WindowOutcome(
            score,
            reason,
            {"verdicts": tuple(verdicts), "verdict_reasons": tuple(reasons)},
        )

    async def _verdicts(
        self, user_content: str, expected: str, contexts: list[str]
    ) -> tuple[list[str], list[str]]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    input=user_content or "（无）",
                    expected_outcome=expected,
                    contexts="\n".join(f"[{i + 1}] {c}" for i, c in enumerate(contexts)),
                    document_count=len(contexts),
                    output=_VerdictsOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"上下文精确率判定输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_VerdictsOut, data).verdicts
            return [_normalize(item.verdict) for item in items], [item.reason for item in items]

        questions = {
            f"n{i}": {
                "type": "noul",
                "instructions": self.score_prompt.body,
                "criteria": {"true": "沾边有用", "false": "无用"},
            }
            for i in range(len(contexts))
        }
        answers = await self.judge.decide(
            {"user_message": user_content, "assistant_output": expected, "nodes": contexts},
            questions,
        )
        verdicts, reasons = [], []
        for i in range(len(contexts)):
            entry = answers.get(f"n{i}")
            if entry is None:
                raise ValueError(f"Jev 判定结果缺 n{i}：{sorted(answers)}")
            verdicts.append("yes" if float(entry["noul"]) >= 0.5 else "no")
            reasons.append("")
        return verdicts, reasons

    async def _reason(
        self,
        user_content: str,
        score: float,
        contexts: list[str],
        verdicts: list[str],
        reasons: list[str],
    ) -> str:
        listed = "\n".join(
            f'{{"verdict": "{v}", "reason": "{r}", "node": {i + 1}}}'
            for i, (v, r) in enumerate(zip(verdicts, reasons, strict=False))
        )
        try:
            raw = await ask(
                self.llm_provider,
                self.reason_prompt.render(
                    score=f"{score:.2f}",
                    input=user_content or "（无）",
                    verdicts=f"[\n{listed}\n]",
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
    useful = sum(1 for v in verdicts if v == "yes")
    return f"{useful}/{len(verdicts)} 个 node 相关（AP {score:.2f}）"


def _normalize(verdict: str) -> str:
    value = (verdict or "").strip().lower()
    if value not in ("yes", "no"):
        raise ValueError(f"verdict 只能是 'yes' / 'no'，收到 {verdict!r}")
    return value
