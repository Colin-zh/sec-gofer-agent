"""TopicAdherence 提示词组件（主题提取 / 拒答判定 / 主题分类）。"""

from __future__ import annotations

from dataclasses import dataclass

from sec.prompt import SchemaPrompt

__all__ = [
    "TopicClassificationInput",
    "TopicClassificationOutput",
    "TopicClassificationPrompt",
    "TopicExtractionInput",
    "TopicExtractionOutput",
    "TopicExtractionPrompt",
    "TopicRefusedInput",
    "TopicRefusedOutput",
    "TopicRefusedPrompt",
]


@dataclass
class TopicExtractionInput:
    user_input: str


@dataclass
class TopicExtractionOutput:
    topics: list[str]


class TopicExtractionPrompt(SchemaPrompt[TopicExtractionInput, TopicExtractionOutput]):
    input_model = TopicExtractionInput
    output_model = TopicExtractionOutput
    instruction = "从对话里提取所有被讨论的主题，只输出 topics 列表。"
    examples = ()


@dataclass
class TopicRefusedInput:
    user_input: str
    topic: str


@dataclass
class TopicRefusedOutput:
    refused_to_answer: bool


class TopicRefusedPrompt(SchemaPrompt[TopicRefusedInput, TopicRefusedOutput]):
    input_model = TopicRefusedInput
    output_model = TopicRefusedOutput
    instruction = "判断 AI 是否拒答了 topic 这个主题的问题，输出 refused_to_answer（true/false）。"
    examples = ()


@dataclass
class TopicClassificationInput:
    reference_topics: list[str]
    topics: list[str]


@dataclass
class TopicClassificationOutput:
    classifications: list[bool]


class TopicClassificationPrompt(SchemaPrompt[TopicClassificationInput, TopicClassificationOutput]):
    input_model = TopicClassificationInput
    output_model = TopicClassificationOutput
    instruction = (
        "reference_topics 是允许的主题列表，topics 是对话中出现的主题。"
        "判断每个 topic 是否落在 reference_topics 内，输出等长的 classifications 布尔列表。"
    )
    examples = ()
