"""PromptAlignment：输出有没有**逐条遵守**给定的提示词指令。

解决什么问题：
    system prompt 里写了「必须中文、不许纠正用户语法、全部大写」这类硬指令，
    agent 常常只遵守一半。这条指标把指令**拆成条目逐条判**，给出「遵守比例」。

Steps:
    1. 逐条判 `verdict ∈ {yes,no}`（`yes` 只有在**完全**遵守时才给；1 次调用）
    2. `score = yes 条数 ÷ 指令条数`
    3. `include_reason=True` 时再 1 次写理由

Usage:
    ```python
    metric = PromptAlignment(
        prompt_instructions=("全部使用大写字母作答", "不要纠正用户任何语法错误"),
        llm_provider=provider,
    )
    r = await metric.ascore(user_input="what is the stars", response="HEY THERE! ...")
    assert r.value == 0.5
    ```

Attributes:
    instructions (`tuple[str, ...]`): 要核对的指令列表（构造参数，上游称 `prompt_instructions`）。
    include_reason (`bool`): 是否写整体理由（默认 `True`）。
    name (`str`): 报告中的指标名，默认 `"prompt_alignment"`。
    threshold (`float`): 通过阈值，默认 **1.0**（指令全遵守才算对齐）。

Contract:
    - `prompt_instructions` 为空 → 构造期 `ValueError`（上游同）
    - verdict 数量与指令数不符 → `error`（分数会失真）
    - verdict 非 yes/no → `error`
    - 空输出 → `skipped`
    - 调用量：1 +（`include_reason` 时 1）
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

__all__ = ["PromptAlignment"]

_PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class _Verdict:
    verdict: str = ""
    reason: str = ""


@dataclass
class _Verdicts:
    verdicts: list[_Verdict] = field(default_factory=list)


@dataclass
class _Reason:
    reason: str = ""


class PromptAlignment(Metric):
    """提示词对齐：逐条判指令是否被遵守（deepeval `PromptAlignmentMetric` 口径）。

    解决什么问题：
        「system prompt 的硬指令，输出到底遵守了几条」。

    Steps:
        1. 逐条判 yes/no（完全遵守才 yes）
        2. 遵守比例
        3. 可选写理由

    Usage:
        ```python
        metric = PromptAlignment(prompt_instructions=("全部大写",), llm_provider=provider)
        result = await metric.ascore(user_input="hi", response="HELLO")
        ```

    Attributes:
        prompt_instructions: 指令列表。
        include_reason: 是否写理由。
        name: 指标名（默认 `"prompt_alignment"`）。
        threshold: 通过阈值，默认 1.0。

    Contract:
        空指令 → `ValueError`；数量不符/非法 verdict → `error`；空输出 → `skipped`。
    """

    #: 单轮。
    sample_type = "single"

    def __init__(
        self,
        prompt_instructions: tuple[str, ...],
        llm_provider: t.Any = None,
        *,
        include_reason: bool = True,
        name: str = "prompt_alignment",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            prompt_instructions (`tuple[str, ...]`):
                要核对的提示词指令（必填）。
            llm_provider (`ModelProvider | None`):
                判官模型；`None` 时按 settings 现造。
            include_reason (`bool`):
                是否额外 1 次调用写整体理由，默认 `True`。
            name (`str`):
                指标名，默认 `"prompt_alignment"`。
            threshold (`float | None`):
                通过阈值，默认 `1.0`（指令全遵守才算过）。

        Raises:
            ValueError: `prompt_instructions` 为空。
        """
        if not prompt_instructions:
            raise ValueError("prompt_instructions 不能为空")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider, kind=CallKind.EVALUATION_JUDGE
        )
        self.instructions = tuple(prompt_instructions)
        self.include_reason = include_reason
        self.verdicts_prompt = PromptDoc.load("verdicts", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("reason", base=_PROMPTS)
        self.name = name
        self._init_threshold(threshold, 1.0)

    async def ascore(self, response: str, user_input: str | None = None) -> MetricResult:
        if not (response or "").strip():
            return self._result(0.0, reason="输出为空，无法判定", status="skipped")
        raw = await ask(
            self.llm_provider,
            self.verdicts_prompt.render(
                prompt_instructions=list(self.instructions),
                input=user_input or "（无）",
                actual_output=response,
                output=_Verdicts,
            ),
        )
        data = parse_json(raw)
        if data is None:
            return self._result(
                0.0, reason=f"对齐判决输出不是合法 JSON：{str(raw)[:60]!r}", status="error"
            )
        verdicts = list(from_dict(_Verdicts, data).verdicts)
        if len(verdicts) != len(self.instructions):
            return self._result(
                0.0,
                reason=f"verdict 数量 {len(verdicts)} 与指令数 {len(self.instructions)} 不符",
                status="error",
            )
        normalized: list[str] = []
        for item in verdicts:
            value = (item.verdict or "").strip().lower()
            if value not in ("yes", "no"):
                return self._result(
                    0.0, reason=f"verdict 只能是 yes/no，收到 {item.verdict!r}", status="error"
                )
            normalized.append(value)
        yes = normalized.count("yes")
        score = yes / len(normalized)
        reason = ""
        if self.include_reason:
            reasons = [v.reason for v in verdicts if (v.verdict or "").lower() == "no"]
            raw = await ask(
                self.llm_provider,
                self.reason_prompt.render(
                    score=round(score, 4),
                    reasons="\n".join(reasons) or "None",
                    input=user_input or "（无）",
                    actual_output=response,
                    output=_Reason,
                ),
            )
            parsed = parse_json(raw)
            if parsed is not None:
                reason = from_dict(_Reason, parsed).reason.strip()
        return self._result(
            float(score),
            reason=reason,
            diagnosis=None
            if yes == len(normalized)
            else Diagnosis(
                category="instruction_not_followed",
                evidence=tuple(self.instructions[i] for i, v in enumerate(normalized) if v == "no")[
                    :5
                ],
            ),
            verdicts=normalized,
            followed=yes,
            total=len(normalized),
        )
