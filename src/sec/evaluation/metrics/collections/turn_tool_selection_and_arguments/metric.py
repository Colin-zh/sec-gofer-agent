"""TurnToolSelectionAndArguments：多轮的「工具选得对不对 + 参数对不对」。

解决什么问题：
    真实场景常常**没有金标轨迹**，只知道有哪些工具可用。这时不能问「调的和期望一不一致」，
    只能问两件事：**选的工具合不合理**、**参数写得对不对**——两面都得过关。

Steps:
    1. 按 `user→assistant` 单元切（沿用 `units.turn_windows` 的单元定义）
    2. 每个单元一次调用评**工具选择**（5 档），一次调用评**参数质量**（仅当该单元确实调了工具）
    3. `score = min(mean(选择分), mean(参数分))`
    4. `include_reason=True`：再两次调用分别写「选择」「参数」的总结

Usage:
    ```python
    metric = TurnToolSelectionAndArguments(
        available_tools=(ToolCall("refund_policy", {}), ToolCall("track_order", {})),
        llm_provider=provider,
    )
    r = await metric.ascore(turns=turns)
    assert 0.0 <= r.value <= 1.0
    ```

Attributes:
    available_tools (`tuple[ToolCall, ...]`): 可用工具清单（构造参数，评测时固定）。
    include_reason (`bool`): 是否生成两段总结（默认 `True`，上游默认）。
    name (`str`): 报告中的指标名，默认 `"turn_tool_selection_and_arguments"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - **两面取 min**：`min(选择均分, 参数均分)`——「工具选对了但参数错」和「参数对但选错工具」都不过
    - 某单元没调工具 → 不参与参数均分（只评选择）；分母为 0 时按 1 处理（上游同）
    - 单元不足 2 轮（缺 assistant）→ 跳过该单元；所有单元都跳过 → `skipped`
    - 分数越界（<0 或 >1）→ `error`（不裁剪成合法值冒充判定）
    - 调用量：2×单元 + 2（`include_reason=True`）
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import ToolCall, Turn
from sec.evaluation.units import unit_interactions
from sec.prompt import PromptDoc, from_dict, parse_json

__all__ = ["TurnToolSelectionAndArguments"]

_PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class _ScoreReason:
    """上游 `ToolSelectionScore` / `ArgumentCorrectnessScore` / `Reason` 的共同形状。"""

    score: float = 0.0
    reason: str = ""


@dataclass
class _Reason:
    reason: str = ""


@dataclass
class _Unit:
    """一个 user→assistant 单元里评这两件事所需的材料。"""

    user_messages: str = ""
    assistant_messages: str = ""
    tools_called: tuple[ToolCall, ...] = field(default_factory=tuple)


class TurnToolSelectionAndArguments(Metric):
    """多轮工具使用：选择 + 参数，取 min（deepeval `ToolUseMetric` 口径）。

    解决什么问题：
        没有金标轨迹时，仍能判断「工具用得合不合理」。

    Steps:
        1. 切单元（user→assistant）
        2. 每单元评选择分；调了工具的单元再评参数分
        3. 两个均分取 min

    Usage:
        ```python
        metric = TurnToolSelectionAndArguments(available_tools=tools, llm_provider=provider)
        result = await metric.ascore(turns=case.turns)
        ```

    Attributes:
        available_tools: 可用工具清单。
        include_reason: 是否生成两段总结。
        name: 指标名（默认 `"turn_tool_selection_and_arguments"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        取 min；单元不足 2 轮跳过；全跳过 → `skipped`；越界 → `error`。
    """

    #: 只支持多轮（上游 `BaseConversationalMetric`）。
    sample_type = "multi"

    def __init__(
        self,
        available_tools: tuple[ToolCall, ...] = (),
        llm_provider: t.Any = None,
        *,
        include_reason: bool = True,
        name: str = "turn_tool_selection_and_arguments",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            available_tools (`tuple[ToolCall, ...]`):
                可用工具清单（评测时固定）；空清单意味着「没有工具可选」，
                此时任何调用都会被判为不恰当。
            llm_provider (`ModelProvider | None`):
                判官模型；`None` 时按 settings 现造。
            include_reason (`bool`):
                是否额外两次调用写「选择」「参数」总结，默认 `True`。
            name (`str`):
                指标名，默认 `"turn_tool_selection_and_arguments"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。

        Raises:
            ValueError: `eval_mode="system_one"` 但没给 `system_one_provider`（由
                `judge_and_provider` 抛出）。
        """
        from sec.llm.calls import CallKind
        from sec.llm.judge import judge_and_provider

        self.llm_provider, self.judge = judge_and_provider(
            llm_provider, kind=CallKind.EVALUATION_JUDGE
        )
        self.available_tools = tuple(available_tools)
        self.include_reason = include_reason
        self.selection_prompt = PromptDoc.load("tool_selection", base=_PROMPTS)
        self.argument_prompt = PromptDoc.load("argument_correctness", base=_PROMPTS)
        self.selection_reason_prompt = PromptDoc.load("tool_selection_final_reason", base=_PROMPTS)
        self.argument_reason_prompt = PromptDoc.load("argument_final_reason", base=_PROMPTS)
        self.name = name
        self._init_threshold(threshold, 0.5)

    def _units(self, turns: tuple[Turn, ...]) -> list[_Unit]:
        """按 `units.unit_interactions` 切单元（user→assistant 为一个单元）。"""
        out: list[_Unit] = []
        for unit in unit_interactions(turns):
            users = [turn.content for turn in unit.turns if turn.role == "user"]
            assistants = [turn.content for turn in unit.turns if turn.role == "assistant"]
            calls = tuple(call for turn in unit.turns for call in (turn.tools_called or ()))
            out.append(
                _Unit(
                    user_messages="\n".join(users),
                    assistant_messages="\n".join(assistants),
                    tools_called=calls,
                )
            )
        return out

    async def _score(self, prompt: PromptDoc, unit: _Unit) -> _ScoreReason:
        raw = await ask(
            self.llm_provider,
            prompt.render(
                user_input=unit.user_messages or "（无）",
                assistant_messages=unit.assistant_messages or "（无）",
                tools_called=", ".join(repr(call) for call in unit.tools_called) or "（无）",
                available_tools=", ".join(repr(tool) for tool in self.available_tools) or "（无）",
                output=_ScoreReason,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"{prompt.name} 输出不是合法 JSON：{str(raw)[:60]!r}")
        return from_dict(_ScoreReason, data)

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        units = self._units(tuple(turns))
        if not units:
            return self._result(
                0.0, reason="没有完整的 user→assistant 单元，无法判定", status="skipped"
            )

        selection_scores: list[float] = []
        argument_scores: list[float] = []
        selection_reasons: list[str] = []
        argument_reasons: list[str] = []
        for unit in units:
            selected = await self._score(self.selection_prompt, unit)
            if not 0.0 <= selected.score <= 1.0:
                return self._result(0.0, reason=f"选择分越界：{selected.score}", status="error")
            selection_scores.append(selected.score)
            selection_reasons.append(selected.reason)
            if unit.tools_called:
                argued = await self._score(self.argument_prompt, unit)
                if not 0.0 <= argued.score <= 1.0:
                    return self._result(0.0, reason=f"参数分越界：{argued.score}", status="error")
                argument_scores.append(argued.score)
                argument_reasons.append(argued.reason)

        selection_mean = sum(selection_scores) / (len(selection_scores) or 1)
        argument_mean = sum(argument_scores) / len(argument_scores) if argument_scores else 0.0
        score = min(selection_mean, argument_mean)

        reasons: list[str] = []
        if self.include_reason:
            for prompt, sub_scores, sub_reasons in (
                (self.selection_reason_prompt, [selection_mean], selection_reasons),
                (self.argument_reason_prompt, [argument_mean], argument_reasons),
            ):
                raw = await ask(
                    self.llm_provider,
                    prompt.render(
                        scores_and_reasons="\n".join(
                            f"score={s:.2f} reason={r}"
                            for s, r in zip(sub_scores, sub_reasons, strict=False)
                        )
                        or "（无）",
                        score=round(score, 4),
                        threshold=self.threshold,
                        output=_Reason,
                    ),
                )
                data = parse_json(raw)
                if data is not None:
                    reasons.append(from_dict(_Reason, data).reason.strip())

        return self._result(
            float(score),
            reason="\n".join(reason for reason in reasons if reason),
            units=len(units),
            selection_mean=round(selection_mean, 4),
            argument_mean=round(argument_mean, 4),
            selection_scores=[round(s, 4) for s in selection_scores],
            argument_scores=[round(s, 4) for s in argument_scores],
        )
