"""Faithfulness 提示词组件（陈述拆解 + NLI）。"""

from __future__ import annotations

from dataclasses import dataclass, field

from sec.prompt import SchemaPrompt

__all__ = [
    "NLIStatementAnswer",
    "NLIStatementInput",
    "NLIStatementOutput",
    "NLIStatementPrompt",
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
        "question 是用户问题，answer 是回答。把 answer 拆成独立的原子 claim"
        "（每条自包含、不依赖上下文、不用代词）。只输出 statements 列表。"
    )
    examples = ()


@dataclass
class NLIStatementAnswer:
    statement: str
    reason: str = ""
    verdict: int = 0


@dataclass
class NLIStatementInput:
    context: str
    statements: list[str]


@dataclass
class NLIStatementOutput:
    statements: list[NLIStatementAnswer] = field(default_factory=list)


class NLIStatementPrompt(SchemaPrompt[NLIStatementInput, NLIStatementOutput]):
    input_model = NLIStatementInput
    output_model = NLIStatementOutput
    instruction = (
        "context 是检索到的上下文，statements 是要核验的 claim 列表。"
        "逐个判断每条 claim 能否由 context 直接支持，verdict=1 表示支持、0 表示不支持。"
    )
    examples = ()
