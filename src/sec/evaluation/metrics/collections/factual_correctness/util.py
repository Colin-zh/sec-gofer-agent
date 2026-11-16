"""FactualCorrectness 提示词组件（claim 拆解 + NLI）。"""

from __future__ import annotations

from dataclasses import dataclass, field

from sec.prompt import SchemaPrompt

__all__ = [
    "ClaimDecompositionInput",
    "ClaimDecompositionOutput",
    "ClaimDecompositionPrompt",
    "NLIStatementAnswer",
    "NLIStatementInput",
    "NLIStatementOutput",
    "NLIStatementPrompt",
]


@dataclass
class ClaimDecompositionInput:
    response: str
    atomicity: str
    coverage: str


@dataclass
class ClaimDecompositionOutput:
    claims: list[str]


class ClaimDecompositionPrompt(SchemaPrompt[ClaimDecompositionInput, ClaimDecompositionOutput]):
    input_model = ClaimDecompositionInput
    output_model = ClaimDecompositionOutput
    instruction = (
        "把 response 拆成可验证的事实性 claim（atomicity/coverage 控制粒度与覆盖率）。"
        "只输出 claims 列表。"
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
        "context 是参考文本，statements 是要核验的 claim 列表。"
        "逐个判断每条 claim 能否由 context 直接支持，verdict=1 表示支持、0 表示不支持。"
    )
    examples = ()
