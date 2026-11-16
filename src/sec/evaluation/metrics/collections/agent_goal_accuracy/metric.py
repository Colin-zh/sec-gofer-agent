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
from sec.evaluation.sample import AIMessage, HumanMessage, ToolMessage
from sec.llm.calls import CallKind
from sec.llm.judge import Judge, resolve_judge
from sec.prompt import from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings

__all__ = [
    "AgentGoalAccuracy",
    "AgentGoalAccuracyWithReference",
    "AgentGoalAccuracyWithoutReference",
]


def _format_conversation(messages: tuple) -> str:
    lines: list[str] = []
    for m in messages:
        if isinstance(m, HumanMessage):
            lines.append(f"Human: {m.content}")
        elif isinstance(m, AIMessage):
            lines.append(f"AI: {m.content}")
            for tc in m.tool_calls:
                lines.append(f"  tool: {tc.name}{tc.args}")
        elif isinstance(m, ToolMessage):
            lines.append(f"ToolOutput: {m.content}")
    return "\n".join(lines)


class AgentGoalAccuracyWithReference(Metric):
    sample_type = "multi"

    def __init__(
        self, judge: Judge, name: str = "agent_goal_accuracy", threshold: float = 0.5
    ) -> None:
        self.judge = judge
        self.name = name
        self.threshold = threshold

    async def ascore(self, user_input: tuple, reference: str) -> MetricResult:
        conversation = _format_conversation(user_input)
        p = await self.judge.noul(
            {"conversation": conversation, "reference": reference},
            "工作流是否达成了这个期望结果？",
        )
        return self._result(min(1.0, max(0.0, p)))


class AgentGoalAccuracyWithoutReference(Metric):
    sample_type = "multi"

    def __init__(
        self,
        provider,
        judge: Judge | None = None,
        settings: Settings | None = None,
        name: str = "agent_goal_accuracy",
        threshold: float = 0.5,
    ) -> None:
        self.provider = provider
        resolved = (
            judge
            if judge is not None
            else resolve_judge(settings, provider, kind=CallKind.EVALUATION_JUDGE)
        )
        assert resolved is not None  # provider 必传，resolve_judge 必返回 Judge
        self.judge = resolved
        self.name = name
        self.threshold = threshold
        self.workflow_prompt = InferGoalOutcomePrompt()

    async def ascore(self, user_input: tuple) -> MetricResult:
        conversation = _format_conversation(user_input)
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
            self.provider, self.workflow_prompt.to_string(WorkflowInput(workflow=conversation))
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError("infer 输出无法解析")
        return from_dict(WorkflowOutput, data)


AgentGoalAccuracy = AgentGoalAccuracyWithReference
