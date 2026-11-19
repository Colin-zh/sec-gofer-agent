"""AgentGoalAccuracy：agent 工作流是否达成用户目标（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.agent_goal_accuracy.util import (
    InferGoalOutcomePrompt,
    WorkflowInput,
    WorkflowOutput,
)
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = [
    "AgentGoalAccuracy",
    "AgentGoalAccuracyWithReference",
    "AgentGoalAccuracyWithoutReference",
]


def _format_conversation(turns: tuple[Turn, ...]) -> str:
    """`Turn` 列表 → 给 judge 看的纯文本（per-turn 工具归属）。"""
    lines: list[str] = []
    for turn in turns:
        if turn.role == "user":
            lines.append(f"Human: {turn.content}")
            continue
        lines.append(f"AI: {turn.content}")
        for call in turn.tools_called or ():
            lines.append(f"  tool: {call.name} {call.args}")
    return "\n".join(lines)


class AgentGoalAccuracyWithReference(Metric):
    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "agent_goal_accuracy",
        threshold: float | None = None,
    ) -> None:
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 0.5)

    async def ascore(self, turns: tuple[Turn, ...], reference: str) -> MetricResult:
        conversation = _format_conversation(turns)
        p = await self.judge.noul(
            {"conversation": conversation, "reference": reference},
            "工作流是否达成了这个期望结果？",
        )
        return self._result(min(1.0, max(0.0, p)))


class AgentGoalAccuracyWithoutReference(Metric):
    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "agent_goal_accuracy",
        threshold: float | None = None,
    ) -> None:
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.workflow_prompt = InferGoalOutcomePrompt()

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        conversation = _format_conversation(turns)
        try:
            out = await self._infer(conversation)
        except Exception as exc:  # noqa: BLE001
            return self._result(
                0.0, reason=f"infer 失败: {type(exc).__name__}: {exc}", status="error"
            )
        p = await self.judge.noul(
            {"desired_outcome": out.user_goal, "arrived_outcome": out.end_state},
            "实际达成的状态是否满足期望目标？",
        )
        return self._result(min(1.0, max(0.0, p)))

    async def _infer(self, conversation: str) -> WorkflowOutput:
        raw = await ask(
            self.llm_provider, self.workflow_prompt.to_string(WorkflowInput(workflow=conversation))
        )
        data = parse_json(raw)
        if data is None:
            # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
            raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
        if data is None:
            raise ValueError("infer 输出无法解析")
        return from_dict(WorkflowOutput, data)


AgentGoalAccuracy = AgentGoalAccuracyWithReference
