"""GoalAccuracy 的输入/输出模型（提示词正文在 `prompts/*.md`）。

| 文件 | 用途 | 对齐 |
| --- | --- | --- |
| `prompts/infer_goal_outcome.md` | 从对话推断 `{user_goal, end_state}` | ragas `InferGoalOutcome` |
| `prompts/compare_outcome.md` | 比较「期望结果」与「实际结果」是否等价 | ragas `CompareOutcome` |
| `prompts/get_accuracy_score.md` | 逐单元 5 档打分 | deepeval 的 goal 维度 |

示例写在正文里（`示例 1: 输入 {...} 输出 {...}`）：那是**给模型看的文本**，
不作为结构化数据被程序读写；JSON Schema 由下面的 dataclass 生成，不手抄。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "CompareOutcomeInput",
    "CompareOutcomeOutput",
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


@dataclass
class CompareOutcomeInput:
    desired_outcome: str
    arrived_outcome: str


@dataclass
class CompareOutcomeOutput:
    reason: str = ""
    verdict: str = "0"  # "0"/"1"
