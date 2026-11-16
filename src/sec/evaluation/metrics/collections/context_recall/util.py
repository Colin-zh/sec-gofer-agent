"""ContextRecall 提示词组件（LLM 合并判定 + reference 要点拆分）。"""

from __future__ import annotations

from dataclasses import dataclass, field

from sec.prompt import SchemaPrompt

__all__ = [
    "ContextRecallInput",
    "ContextRecallOut",
    "ContextRecallPrompt",
    "ReferenceClaimInput",
    "ReferenceClaimOutput",
    "ReferenceClaimPrompt",
]


@dataclass
class ContextRecallInput:
    reference: str
    retrieved: str


@dataclass
class ContextRecallOut:
    found: int
    total: int
    missing: list[str] = field(default_factory=list)


class ContextRecallPrompt(SchemaPrompt[ContextRecallInput, ContextRecallOut]):
    input_model = ContextRecallInput
    output_model = ContextRecallOut
    instruction = (
        "reference 是应检索到的信息，retrieved 是实际检索片段。"
        "判断 reference 里的每条能否在 retrieved 中找到（语义相同即可）。"
        "found 是找到的条数，total 是总条数，missing 是没找到的列表。"
    )
    examples = ()


@dataclass
class ReferenceClaimInput:
    text: str


@dataclass
class ReferenceClaimOutput:
    claims: list[str]


class ReferenceClaimPrompt(SchemaPrompt[ReferenceClaimInput, ReferenceClaimOutput]):
    input_model = ReferenceClaimInput
    output_model = ReferenceClaimOutput
    instruction = "把 text 拆成需要逐条核对的独立要点，只输出 claims 列表。"
    examples = ()
