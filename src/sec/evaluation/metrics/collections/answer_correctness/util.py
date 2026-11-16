"""AnswerCorrectness 提示词组件（陈述拆解 + TP/FP/FN 分类）。"""

from __future__ import annotations

from dataclasses import dataclass

from sec.prompt import SchemaPrompt

__all__ = [
    "ClassificationWithReason",
    "CorrectnessClassifierInput",
    "CorrectnessClassifierPrompt",
    "StatementGeneratorInput",
    "StatementGeneratorOutput",
    "StatementGeneratorPrompt",
]


@dataclass
class StatementGeneratorInput:
    question: str
    answer: str


@dataclass
class StatementGeneratorOutput:
    statements: list[str]


class StatementGeneratorPrompt(SchemaPrompt[StatementGeneratorInput, StatementGeneratorOutput]):
    input_model = StatementGeneratorInput
    output_model = StatementGeneratorOutput
    instruction = (
        "question 是用户问题，answer 是回答。把 answer 拆成独立的原子陈述"
        "（每条自包含、不依赖上下文、不用代词）。"
        "只输出 statements 列表。"
    )
    examples = ()


@dataclass
class CorrectnessClassifierInput:
    question: str
    answer: list[str]
    ground_truth: list[str]


@dataclass
class ClassificationWithReason:
    TP: list[str]
    FP: list[str]
    FN: list[str]


class CorrectnessClassifierPrompt(
    SchemaPrompt[CorrectnessClassifierInput, ClassificationWithReason]
):
    input_model = CorrectnessClassifierInput
    output_model = ClassificationWithReason
    instruction = (
        "answer 是回答拆出的陈述，ground_truth 是参考答案拆出的陈述。"
        "分类：TP=回答中与参考一致的陈述；FP=回答中参考没有的陈述；FN=参考中回答缺失的陈述。"
        "只输出 TP/FP/FN 三个列表。"
    )
    examples = ()
