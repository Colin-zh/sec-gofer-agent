"""ContextEntityRecall 提示词组件（实体提取）。"""

from __future__ import annotations

from dataclasses import dataclass

from sec.prompt import SchemaPrompt

__all__ = ["EntitiesList", "ExtractEntitiesInput", "ExtractEntitiesPrompt"]


@dataclass
class ExtractEntitiesInput:
    text: str


@dataclass
class EntitiesList:
    entities: list[str]


class ExtractEntitiesPrompt(SchemaPrompt[ExtractEntitiesInput, EntitiesList]):
    input_model = ExtractEntitiesInput
    output_model = EntitiesList
    instruction = (
        "text 是一段文本。提取其中出现的命名实体（人名、地名、组织、日期、专有名词等），"
        "只输出 entities 列表。"
    )
    examples = ()
