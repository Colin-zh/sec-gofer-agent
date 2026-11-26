"""ToolArgumentCorrectness：工具调用的**参数**是否正确（对齐 deepeval 同名口径）。

解决什么问题：
    「工具选对了，参数写对了吗」——只判参数，不管选型，也不需要金标轨迹。
    text-to-SQL / 查单号 / 填日期这类场景，参数错一个字就是错，靠确定性规则判不了。

Steps:
    1. 取实际调用（`tools_called` → `turns[*].tools_called` → trace 里的 tool span）
    2. 逐条判 `verdict ∈ {yes, no}`（**没传参数的调用直接判 no**）
    3. `score = yes 数 ÷ 调用数`；`include_reason=True` 时再 1 次调用写理由

Usage:
    ```python
    metric = ToolArgumentCorrectness(llm_provider=provider)
    r = await metric.ascore(
        user_input="查一下订单 A1 的物流",
        tools_called=(ToolCall("track_order", {"order_id": "A1"}),),
    )
    assert r.value == 1.0
    ```

Attributes:
    include_reason (`bool`): 是否额外 1 次调用生成整体理由（默认 `True`，上游默认）。
    name (`str`): 报告中的指标名，默认 `"tool_argument_correctness"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - 判据是**模型**，不是规则；LLM 后端一次判完全部调用，Jev 后端逐条 `noul`
    - `verdict` 只接受 `yes` / `no`；出现其它值 → `error`（不猜）
    - 没有任何工具调用 → `skipped`（没东西可判，不是满分）
    - 三个数据源都没有 → `skipped`
    - 调用量：LLM = 1 + (1 if include_reason) ；Jev = N + (1 if include_reason)
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections._tool import tool_calls_from
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.evaluation.sample import ToolCall, Turn
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.observability.tracing import Span
from sec.prompt import PromptDoc, from_dict, parse_json

__all__ = ["ToolArgumentCorrectness"]

_PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class _Verdict:
    """单条判决（上游 `ArgumentCorrectnessVerdict`）。"""

    verdict: str = ""
    reason: str = ""


@dataclass
class _Verdicts:
    """判决列表（上游 `Verdicts`）。"""

    verdicts: list[_Verdict] = field(default_factory=list)


@dataclass
class _ReasonOut:
    reason: str = ""


class ToolArgumentCorrectness(Metric):
    """参数正确性：逐调用 yes/no，`score = yes 占比`（deepeval 口径）。

    解决什么问题：
        「参数写对了吗」——不需要金标轨迹，只要用户请求 + 实际调用。

    Steps:
        1. 取实际调用
        2. 逐条判参数是否相关且正确（没参数直接 no）
        3. yes 占比；可选生成理由

    Usage:
        ```python
        metric = ToolArgumentCorrectness(llm_provider=provider)
        result = await metric.ascore(user_input="查订单 A1", tools_called=calls)
        ```

    Attributes:
        include_reason: 是否生成整体理由。
        name: 指标名（默认 `"tool_argument_correctness"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        `verdict` 非 yes/no → `error`；无调用 → `skipped`；无数据源 → `skipped`。
    """

    #: 单轮 / 多轮都支持。
    sample_type = None

    def __init__(
        self,
        llm_provider: t.Any = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: t.Any = None,
        include_reason: bool = True,
        name: str = "tool_argument_correctness",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            llm_provider (`ModelProvider | None`):
                判官模型；`None` 时按 settings 现造。
            system_one_provider (`SystemOneProvider | None`):
                Jev 后端；给了就走 Jev 逐条判定。
            eval_mode (`EvalModeName | None`):
                `"llm"` / `"system_one"`，显式指定判官后端。
            settings (`Settings | None`):
                配置对象，一般不传。
            include_reason (`bool`):
                是否额外 1 次调用生成整体理由，默认 `True`（上游默认）。
            name (`str`):
                指标名，默认 `"tool_argument_correctness"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。

        Raises:
            ValueError: `eval_mode="system_one"` 但没给 `system_one_provider`。
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.include_reason = include_reason
        self.verdicts_prompt = PromptDoc.load("verdicts", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("reason", base=_PROMPTS)
        self.name = name
        self._init_threshold(threshold, 0.5)

    async def _verdicts(self, user_input: str, calls: tuple[ToolCall, ...]) -> list[_Verdict]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    input=user_input or "（无）",
                    tools_called=", ".join(repr(call) for call in calls),
                    output=_Verdicts,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"参数判决输出不是合法 JSON：{str(raw)[:60]!r}")
            return list(from_dict(_Verdicts, data).verdicts)

        out: list[_Verdict] = []
        for call in calls:
            probability = await self.judge.noul(
                {"input": user_input, "tool_call": repr(call)},
                "这个工具调用的输入参数是否相关且正确地回应了输入？如果没有输入参数，回答 no。",
            )
            out.append(
                _Verdict(verdict="yes" if probability >= 1.0 else "no", reason="（Jev 判定）")
            )
        return out

    async def ascore(
        self,
        tools_called: tuple[ToolCall, ...] | None = None,
        turns: tuple[Turn, ...] | None = None,
        trace: Span | None = None,
        user_input: str | None = None,
    ) -> MetricResult:
        calls = tool_calls_from(tools_called=tools_called, turns=turns, trace=trace)
        if calls is None:
            return self._result(
                0.0,
                reason="样本没有 tools_called / turns / trace，无法判定工具调用",
                status="skipped",
            )
        if not calls:
            return self._result(0.0, reason="没有任何工具调用，不适用", status="skipped")

        verdicts = await self._verdicts(user_input or "", calls)
        normalized: list[str] = []
        for item in verdicts:
            value = (item.verdict or "").strip().lower()
            if value not in ("yes", "no"):
                return self._result(
                    0.0,
                    reason=f"verdict 只能是 yes/no，收到 {item.verdict!r}",
                    status="error",
                )
            normalized.append(value)
        if len(normalized) != len(calls):
            return self._result(
                0.0,
                reason=f"verdict 数量 {len(normalized)} 与调用数 {len(calls)} 不一致",
                status="error",
            )

        yes = normalized.count("yes")
        score = yes / len(normalized)
        reason = ""
        if self.include_reason:
            incorrect = [
                f"{calls[i].name}: {v.reason}"
                for i, v in enumerate(verdicts)
                if normalized[i] == "no"
            ]
            raw = await ask(
                self.llm_provider,
                self.reason_prompt.render(
                    score=round(score, 4),
                    incorrect_reasons="\n".join(incorrect) or "（无）",
                    input=user_input or "（无）",
                    tools_called=", ".join(repr(call) for call in calls),
                    output=_ReasonOut,
                ),
            )
            data = parse_json(raw)
            if data is not None:
                reason = from_dict(_ReasonOut, data).reason.strip()

        return self._result(
            float(score),
            reason=reason,
            diagnosis=None
            if score >= 1.0
            else Diagnosis(
                category="tool_argument_mismatch",
                evidence=tuple(
                    f"{calls[i].name}: {v.reason}"
                    for i, v in enumerate(verdicts)
                    if normalized[i] == "no"
                )[:5],
            ),
            verdicts=normalized,
            yes=yes,
            total=len(normalized),
        )
