"""TurnFaithfulness：多轮里**哪一轮开始编**（对齐 deepeval `TurnFaithfulnessMetric`）。

单轮的忠实性看 `Faithfulness`（`retrieved_contexts` ↔ `response`）；多轮场景里**每轮自带检索**，
证据必须按窗口累积，否则「第 3 轮引用第 1 轮查到的内容」会被判成无依据。

**上游口径（1:1 迁移）**：

```text
1. 切交互单元 → 每个单元一个滑动窗口（window_size=10，往前取）
2. 每个窗口（4 次调用，我们省掉 2 次 reason）：
   truths  ← 窗口内所有 turn 的 retrieval_context（原子、显式、不合并、按阅读顺序）
   claims  ← 只从 assistant 输出抽；用户消息只用于消解代词
   verdict ← 每条 claim 对 truths：yes / no / borderline
   窗口分  = passing / claims 数；passing = {yes} ∪ {borderline}
             （penalize_ambiguous_claims=True 时只留 {yes}）
3. 总分 = 各窗口分的均值
```

**相对上游的两处改动**（都不冒充分数）：

1. 某窗口 0 条 claim → **跳过该窗口**（上游给 1.0——抽断言失败会表现成「完全忠实」）
2. 某窗口没有任何 `retrieval_context` → **跳过该窗口**（没有证据就没有「忠实」可言）
3. 不做 LLM 版 reason（上游每窗口 1 次 + 末尾 1 次）；score 确定性给出，`traces` 里有逐窗口明细
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.evaluation.sample import Turn, flatten_texts
from sec.evaluation.units import unit_interactions
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["TurnFaithfulness"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

_YES, _NO, _BORDERLINE = "yes", "no", "borderline"


@dataclass
class _TruthsOut:
    truths: list[str]


@dataclass
class _ClaimsOut:
    claims: list[str]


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


@dataclass(frozen=True, slots=True)
class _WindowScore:
    """一个窗口的结果（进 `traces`，能定位到「第几轮开始编」）。"""

    unit_index: int
    score: float
    claims: tuple[str, ...]
    verdicts: tuple[str, ...]
    reason: str = ""


class TurnFaithfulness(Metric):
    """逐窗口的忠实性：窗口内 assistant 的断言有多少被该窗口累积的检索证据支撑。

    解决什么问题：**多轮对话里哪一轮开始编**。每一轮可以有自己的 `Turn.retrieval_context`，
    所以证据按窗口累积、按窗口判定；单轮场景直接用 `Faithfulness` 更便宜。

    Steps:

    1. 切交互单元（`unit_interactions`），每个单元一个滑动窗口（`window_size=10`，含当前单元往前取）
    2. 每窗口 3 次调用：抽 `truths`（窗口内全部 `retrieval_context`）→ 抽 `claims`（只从
       assistant 输出，用户消息仅用于消解代词）→ 逐条判 `yes/no/borderline`
    3. 窗口分 = `passing / claims 数`（`passing = {yes} ∪ {borderline}`，可收紧成 `{yes}`）
    4. 总分 = 各窗口均值；没有 claim 或没有证据的窗口被跳过

    Usage:

    ```python
    from sec.evaluation import ConversationalTestCase, Turn
    from sec.evaluation.metrics import TurnFaithfulness
    from sec.llm.providers import resolve_provider

    case = ConversationalTestCase(
        turns=(
            Turn(role="user", content="退款要多久？"),
            Turn(
                role="assistant",
                content="3 个工作日原路退回。",
                retrieval_context=("退款将在 3 个工作日内原路退回。",),
            ),
            Turn(role="user", content="运费谁出？"),
            Turn(
                role="assistant",
                content="运费由买家承担。",
                retrieval_context=("退回运费由买家承担。",),
            ),
        )
    )

    provider = resolve_provider()
    metric = TurnFaithfulness(llm_provider=provider)     # 2 个窗口 → 6 次调用
    result = await metric.ascore(case.turns)
    print(result.value, result.traces["windows"])
    ```

    Attributes:

    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `truths_prompt` / `claims_prompt` / `verdicts_prompt`：三步提示词（上游同名模板中文版）
    - `score_prompt`：Jev 后端的判据（`_experimental_system_one_verdict`）
    - `window_size`：滑动窗口覆盖多少个交互单元，默认 10
    - `penalize_ambiguous_claims`：`borderline` 算不算失败（默认算通过，与上游一致）
    - `truths_extraction_limit`：每个窗口最多抽几条事实，默认不限
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 切不出交互单元 | `skipped` |
    | 所有窗口都没有 `retrieval_context` | `skipped`（没有证据就没有「忠实」可言） |
    | 所有窗口都抽不出 claim | `skipped`（上游给 1.0） |
    | 输出不是合法 JSON / verdict 数量不符 / verdict 非法 | `error` |
    """

    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        window_size: int = 10,
        penalize_ambiguous_claims: bool = False,
        truths_extraction_limit: int | None = None,
        include_reason: bool = True,
        name: str = "turn_faithfulness",
        threshold: float | None = None,
    ) -> None:
        """初始化逐窗口忠实性指标。

        Parameters:

        - `llm_provider`：主模型（抽事实、抽断言都用它）。`None` → 从 `settings` /
          `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`，
          只有判定那一步走 Jev（抽事实 / 抽断言仍走 LLM）
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `window_size`：滑动窗口覆盖多少个交互单元（deepeval 同名参数，默认 10）
        - `penalize_ambiguous_claims`：`borderline` 算不算失败，默认 `False`（算通过）
        - `truths_extraction_limit`：每个窗口最多抽几条事实；`None` 表示不限
        - `include_reason`：是否用 LLM 写理由（上游默认 `True`）。`True` 时每窗口多 1 次调用、
          末尾再多 1 次；`False` 省掉这些调用，reason 退化成确定性摘要
        - `name`：报告里的指标名，默认 `"turn_faithfulness"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`window_size < 1`，或 `truths_extraction_limit < 1`
        """
        if window_size < 1:
            raise ValueError(f"window_size 必须 ≥ 1，收到 {window_size!r}")
        if truths_extraction_limit is not None and truths_extraction_limit < 1:
            raise ValueError(f"truths_extraction_limit 必须 ≥ 1，收到 {truths_extraction_limit!r}")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.window_size = window_size
        self.penalize_ambiguous_claims = penalize_ambiguous_claims
        self.truths_extraction_limit = truths_extraction_limit
        self.include_reason = include_reason
        self.truths_prompt = PromptDoc.load("truths", base=_PROMPTS)
        self.claims_prompt = PromptDoc.load("claims", base=_PROMPTS)
        self.verdicts_prompt = PromptDoc.load("verdicts", base=_PROMPTS)
        self.score_prompt = PromptDoc.load("system_one_verdict", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("reason", base=_PROMPTS)
        self.final_reason_prompt = PromptDoc.load("final_reason", base=_PROMPTS)

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        units = unit_interactions(turns)
        if not units:
            return self._result(
                0.0,
                reason="没有可评的交互单元（需要 user 请求 + assistant 回复成对出现）",
                status="skipped",
            )

        passing = {_YES} if self.penalize_ambiguous_claims else {_YES, _BORDERLINE}

        scored: list[_WindowScore] = []
        no_evidence = 0
        no_claims = 0
        for index in range(len(units)):
            window = units[max(0, index - self.window_size + 1) : index + 1]
            window_turns = tuple(turn for unit in window for turn in unit.turns)
            contexts = [
                text
                for turn in window_turns
                for text in (flatten_texts(turn.retrieval_context) or ())
                if text.strip()
            ]
            if not contexts:
                no_evidence += 1
                continue

            user_content = "\n".join(
                turn.content for turn in window_turns if turn.role == "user" and turn.content
            )
            assistant_content = "\n".join(
                turn.content for turn in window_turns if turn.role == "assistant" and turn.content
            )
            claims = await self._claims(user_content, assistant_content)
            if not claims:
                no_claims += 1
                continue

            truths = await self._truths(contexts)
            verdicts, verdict_reasons = await self._verdicts(claims, truths)
            passed = sum(1 for v in verdicts if v in passing)
            window_score = passed / len(verdicts)
            window_reason = ""
            if self.include_reason:
                contradictions = [
                    reason
                    for verdict, reason in zip(verdicts, verdict_reasons, strict=False)
                    if verdict == _NO and reason
                ]
                window_reason = await self._reason(window_score, contradictions)
            scored.append(
                _WindowScore(
                    unit_index=index,
                    score=window_score,
                    claims=tuple(claims),
                    verdicts=tuple(verdicts),
                    reason=window_reason,
                )
            )

        if not scored:
            if no_evidence >= len(units):
                return self._result(
                    0.0,
                    reason="所有窗口里都没有 retrieval_context：没有证据就没有「忠实」可言",
                    status="skipped",
                )
            return self._result(
                0.0,
                reason="所有窗口都抽不出 assistant 的断言（上游此时给 1.0，我们不冒充完全忠实）",
                status="skipped",
            )

        score = sum(w.score for w in scored) / len(scored)
        worst = min(scored, key=lambda w: w.score)
        unsupported = tuple(
            claim
            for w in scored
            for claim, verdict in zip(w.claims, w.verdicts, strict=False)
            if verdict not in passing
        )
        ok = self.passed(score)
        if self.include_reason:
            reason = await self._final_reason(score, ok, [w.reason for w in scored])
        else:
            reason = (
                f"{len(scored)} 窗口均值（{len(units)} 单元，最低为第 {worst.unit_index + 1} 个）"
                if ok
                else f"{len(unsupported)} 条断言无依据，最低窗口是第 {worst.unit_index + 1} 个："
                + "；".join(unsupported[:3])
            )
        return self._result(
            score,
            reason=reason,
            diagnosis=None
            if ok
            else Diagnosis(
                category="unsupported_claim",
                evidence=unsupported,
                suggestion="每一轮的回答只使用该窗口内检索到的证据",
            ),
            windows=[
                {
                    "unit_index": w.unit_index,
                    "score": w.score,
                    "claims": w.claims,
                    "verdicts": w.verdicts,
                    "reason": w.reason,
                }
                for w in scored
            ],
        )

    async def _reason(self, score: float, contradictions: list[str]) -> str:
        """窗口级理由（上游 `generate_reason`）：只喂 NO 的 verdict reason。"""
        raw = await ask(
            self.llm_provider,
            self.reason_prompt.render(
                score=f"{score:.2f}",
                contradictions=contradictions or ["（无）"],
                output=_ReasonOut,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"窗口理由输出不是合法 JSON：{str(raw)[:60]!r}")
        return from_dict(_ReasonOut, data).reason

    async def _final_reason(self, score: float, success: bool, reasons: list[str]) -> str:
        """最终理由（上游 `generate_final_reason`）：把各窗口理由合成一段。"""
        raw = await ask(
            self.llm_provider,
            self.final_reason_prompt.render(
                final_score=f"{score:.2f}",
                success="通过" if success else "未通过",
                reasons=reasons or ["（无）"],
                output=_ReasonOut,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"最终理由输出不是合法 JSON：{str(raw)[:60]!r}")
        return from_dict(_ReasonOut, data).reason

    async def _truths(self, contexts: list[str]) -> list[str]:
        limit = self.truths_extraction_limit
        raw = await ask(
            self.llm_provider,
            self.truths_prompt.render(
                limit_description=_limit_description(limit),
                reference_context="\n\n".join(contexts),
                output=_TruthsOut,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"事实抽取输出不是合法 JSON：{str(raw)[:60]!r}")
        return [s.strip() for s in from_dict(_TruthsOut, data).truths if s.strip()]

    async def _claims(self, user_input: str, assistant_output: str) -> list[str]:
        raw = await ask(
            self.llm_provider,
            self.claims_prompt.render(
                input=user_input or "（无）",
                assistant_output=assistant_output,
                output=_ClaimsOut,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"断言抽取输出不是合法 JSON：{str(raw)[:60]!r}")
        return [s.strip() for s in from_dict(_ClaimsOut, data).claims if s.strip()]

    async def _verdicts(self, claims: list[str], truths: list[str]) -> tuple[list[str], list[str]]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    reference_context="\n".join(f"- {t}" for t in truths),
                    claims=claims,
                    output=_VerdictsOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"忠实性判定输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_VerdictsOut, data).verdicts
            if len(items) != len(claims):
                raise ValueError(f"verdict 数量 {len(items)} 与 claim 数 {len(claims)} 不一致")
            return [_normalize(item.verdict) for item in items], [item.reason for item in items]

        questions = {
            f"c{i}": {
                "type": "noul",
                "instructions": f"claim「{claim}」是否被 reference_context 里至少一条事实支撑？",
                "criteria": {"true": "至少一条事实直接支撑", "false": "与事实矛盾或没有支撑"},
            }
            for i, claim in enumerate(claims)
        }
        answers = await self.judge.decide(
            {"reference_context": truths, "claims": claims}, questions
        )
        verdicts, reasons = [], []
        for i in range(len(claims)):
            entry = answers.get(f"c{i}")
            if entry is None:
                raise ValueError(f"Jev 判定结果缺 c{i}：{sorted(answers)}")
            verdicts.append(_YES if float(entry["noul"]) >= 0.5 else _NO)
            reasons.append("")
        return verdicts, reasons


def _normalize(verdict: str) -> str:
    """三值判定归一；非法值直接抛（`error`）。"""
    value = (verdict or "").strip().lower()
    if value not in (_YES, _NO, _BORDERLINE):
        raise ValueError(f"verdict 只能是 yes/no/borderline，收到 {verdict!r}")
    return value


def _limit_description(limit: int | None) -> str:
    """deepeval `_turn_faithfulness_limit_description` 的中文版。"""
    if limit is None:
        return "事实性的、显式的事实"
    if limit == 1:
        return "一条事实性的、显式的事实"
    return f"{limit} 条事实性的、显式的事实"
