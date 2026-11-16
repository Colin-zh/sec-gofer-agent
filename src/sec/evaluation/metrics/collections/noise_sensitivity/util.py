"""NoiseSensitivity 提示词组件（陈述拆解 + NLI）。"""

from __future__ import annotations

from dataclasses import dataclass, field

from sec.prompt import SchemaPrompt

__all__ = [
    "StatementFaithfulnessAnswer",
    "StatementFaithfulnessInput",
    "StatementFaithfulnessOutput",
    "StatementFaithfulnessPrompt",
    "StatementGeneratorInput",
    "StatementGeneratorOutput",
    "StatementGeneratorPrompt",
]


@dataclass
class StatementGeneratorInput:
    question: str
    text: str


@dataclass
class StatementGeneratorOutput:
    statements: list[str]


class StatementGeneratorPrompt(SchemaPrompt[StatementGeneratorInput, StatementGeneratorOutput]):
    input_model = StatementGeneratorInput
    output_model = StatementGeneratorOutput
    instruction = "把 text 拆成独立的原子陈述（自包含、无代词）。只输出 statements 列表。"
    examples = ()


@dataclass
class StatementFaithfulnessAnswer:
    statement: str
    verdict: int = 0


@dataclass
class StatementFaithfulnessInput:
    context: str
    statements: list[str]


@dataclass
class StatementFaithfulnessOutput:
    statements: list[StatementFaithfulnessAnswer] = field(default_factory=list)


class StatementFaithfulnessPrompt(
    SchemaPrompt[StatementFaithfulnessInput, StatementFaithfulnessOutput]
):
    input_model = StatementFaithfulnessInput
    output_model = StatementFaithfulnessOutput
    instruction = (
        "context 是上下文，statements 是要核验的陈述列表。"
        "逐个判断每条陈述能否由 context 直接支持，verdict=1 表示支持、0 表示不支持。"
    )
    examples = ()
