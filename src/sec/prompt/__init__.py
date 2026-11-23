"""prompt 包：sec 的通用提示词能力。

以 ragas 新版 prompt 架构为准。基础设施集中在此，各域（compact / memory /
guardrails / evaluation）的提示词定义跟随所属模块，但都消费这里的基类。

设计文档：docs/notes/SecGoferAgent/prompt/提示词总览.md
"""

from sec.prompt._util import clip, parse_json
from sec.prompt.base import Prompt, SchemaPrompt
from sec.prompt.doc import PromptDoc
from sec.prompt.fewshot import (
    EmbeddingExampleStore,
    ExampleStore,
    StaticExampleStore,
    cosine,
    default_text_of,
)
from sec.prompt.mixin import PromptMixin
from sec.prompt.schema import from_dict, schema_of, to_dict, validate_dict

__all__ = [
    "EmbeddingExampleStore",
    "ExampleStore",
    "Prompt",
    "PromptDoc",
    "PromptMixin",
    "SchemaPrompt",
    "StaticExampleStore",
    "clip",
    "cosine",
    "default_text_of",
    "from_dict",
    "parse_json",
    "schema_of",
    "to_dict",
    "validate_dict",
]
