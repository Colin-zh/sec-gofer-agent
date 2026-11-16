"""Prompt 抽象：Prompt（字符串模板）+ SchemaPrompt（结构化 JSON 输出）。

以 ragas 新版 `prompt/metrics/base_prompt.py::BasePrompt[In,Out]` 为准
（不是旧版 `prompt/base.py::BasePrompt`）。

设计文档：docs/notes/SecGoferAgent/prompt/提示词总览.md
"""

from __future__ import annotations

import json
import typing as t
from abc import ABC

from sec.prompt.schema import schema_of, to_dict
from sec.utils import camel_to_snake

__all__ = ["Prompt", "SchemaPrompt"]


class Prompt:
    """字符串模板 prompt（自由文本输出，如 compact 摘要）。

    子类写死 `instruction`（含 `{占位符}`）与可选 `examples`；
    `format(**kwargs)` 填充占位符并拼上 examples。
    """

    instruction: str
    examples: tuple[tuple[dict, dict], ...] = ()

    def __init__(self, name: str | None = None) -> None:
        self.name = name or camel_to_snake(self.__class__.__name__)

    def format(self, **kwargs: t.Any) -> str:
        text = self.instruction.format(**kwargs)
        if not self.examples:
            return text
        parts = [text]
        for i, (inp, out) in enumerate(self.examples, 1):
            parts.append(
                f"示例 {i}:\n输入: {json.dumps(inp, ensure_ascii=False)}\n"
                f"输出: {json.dumps(out, ensure_ascii=False)}"
            )
        return "\n\n".join(parts)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(name={self.name})"


class SchemaPrompt[InputT, OutputT](ABC):
    """结构化 JSON 输出 prompt（= ragas 新版 `BasePrompt[In,Out]`）。

    子类写死 `input_model` / `output_model` / `instruction` / `examples`（均为 dataclass）；
    `to_string(data)` 拼出「instruction + JSON Schema + examples + 输入」。
    """

    input_model: type[InputT]
    output_model: type[OutputT]
    instruction: str
    examples: tuple[tuple[InputT, OutputT], ...] = ()

    def __init__(self, name: str | None = None, language: str = "english") -> None:
        self.name = name or camel_to_snake(self.__class__.__name__)
        self.language = language

    def to_string(self, data: InputT) -> str:
        parts = [self.instruction, ""]
        parts.append("请只输出符合以下 JSON Schema 的 JSON（不要用单引号、不要加解释）：")
        parts.append(json.dumps(schema_of(self.output_model), ensure_ascii=False))
        if self.examples:
            parts.append("示例：")
            for i, (inp, out) in enumerate(self.examples, 1):
                parts.append(f"输入 {i}: {json.dumps(to_dict(inp), ensure_ascii=False)}")
                parts.append(f"输出 {i}: {json.dumps(to_dict(out), ensure_ascii=False)}")
        parts.append("现在处理以下输入：")
        parts.append(json.dumps(to_dict(data), ensure_ascii=False))
        parts.append("输出：")
        return "\n".join(parts)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(name={self.name}, language={self.language})"
