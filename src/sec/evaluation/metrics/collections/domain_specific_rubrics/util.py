"""Rubrics 提示词组件（1~5 打分 + feedback）。"""

from __future__ import annotations

from dataclasses import dataclass

from sec.prompt import SchemaPrompt

__all__ = [
    "DEFAULT_REFERENCE_FREE_RUBRICS",
    "DEFAULT_WITH_REFERENCE_RUBRICS",
    "RubricScoreInput",
    "RubricScoreOutput",
    "RubricScorePrompt",
    "format_rubrics",
]

DEFAULT_REFERENCE_FREE_RUBRICS = {
    "score1_description": "完全错误或无关",
    "score2_description": "部分正确但有重大错误",
    "score3_description": "基本正确但缺细节",
    "score4_description": "正确，仅轻微遗漏",
    "score5_description": "完全正确且完整",
}

DEFAULT_WITH_REFERENCE_RUBRICS = {
    "score1_description": "与参考严重不符",
    "score2_description": "部分与参考一致，但有关键错误",
    "score3_description": "与参考大体一致，缺部分细节",
    "score4_description": "与参考一致，仅轻微遗漏",
    "score5_description": "与参考完全一致且完整",
}


def format_rubrics(rubrics: dict[str, str]) -> str:
    return "\n".join(f"- {k}: {v}" for k, v in rubrics.items())


@dataclass
class RubricScoreInput:
    user_input: str | None = None
    response: str | None = None
    retrieved_contexts: list[str] | None = None
    reference_contexts: list[str] | None = None
    reference: str | None = None


@dataclass
class RubricScoreOutput:
    score: float
    feedback: str = ""


class RubricScorePrompt(SchemaPrompt[RubricScoreInput, RubricScoreOutput]):
    input_model = RubricScoreInput
    output_model = RubricScoreOutput
    instruction = (
        "按下面的 Scoring Rubrics 给 response 打分（1~5 的整数），"
        "输出 score 和 feedback（一句话说明）。"
    )
    examples = ()
