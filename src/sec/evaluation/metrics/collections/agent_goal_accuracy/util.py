"""AgentGoalAccuracy 提示词组件（目标/终态推断 + 比较）。"""

from __future__ import annotations

from dataclasses import dataclass

from sec.prompt import SchemaPrompt

__all__ = [
    "CompareOutcomeInput",
    "CompareOutcomeOutput",
    "CompareOutcomePrompt",
    "InferGoalOutcomePrompt",
    "WorkflowInput",
    "WorkflowOutput",
]


@dataclass
class WorkflowInput:
    workflow: str


@dataclass
class WorkflowOutput:
    user_goal: str
    end_state: str


class InferGoalOutcomePrompt(SchemaPrompt[WorkflowInput, WorkflowOutput]):
    input_model = WorkflowInput
    output_model = WorkflowOutput
    instruction = (
        "workflow 是一段 agent 工作流对话。"
        "推断用户的目标（user_goal）与最终达成的状态（end_state）。"
    )
    examples = ()


@dataclass
class CompareOutcomeInput:
    desired_outcome: str
    arrived_outcome: str


@dataclass
class CompareOutcomeOutput:
    reason: str = ""
    verdict: str = "0"  # "0"/"1"


class CompareOutcomePrompt(SchemaPrompt[CompareOutcomeInput, CompareOutcomeOutput]):
    input_model = CompareOutcomeInput
    output_model = CompareOutcomeOutput
    instruction = (
        "desired_outcome 是期望达成的结果，arrived_outcome 是实际达成的结果。"
        '判断实际是否达成期望，verdict 输出 "1"（达成）或 "0"（未达成），并给一句 reason。'
    )
    examples = ()
