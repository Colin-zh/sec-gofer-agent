"""Prompt 抽象：Prompt（字符串模板）+ SchemaPrompt（结构化 JSON 输出）。

以 ragas 新版 `prompt/metrics/base_prompt.py::BasePrompt[In,Out]` 为准
（不是旧版 `prompt/base.py::BasePrompt`）。

设计文档：docs/notes/SecGoferAgent/prompt/提示词总览.md
"""

from __future__ import annotations

import json
import typing as t
from abc import ABC

from sec.prompt.fewshot import ExampleStore
from sec.prompt.schema import schema_of, to_dict
from sec.utils import camel_to_snake

__all__ = ["Prompt", "SchemaPrompt"]


def _jsonable(value: t.Any) -> dict:
    """示例归一化为 dict：既支持 dataclass（静态 examples），也支持 `Mapping`（示例库）。"""
    if isinstance(value, dict):
        return dict(value)
    return to_dict(value)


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
    example_store: ExampleStore | None = None
    """动态示例库（可选）。声明了就优先用 `ato_string()`；静态 `examples` 仍兼容。"""

    def __init__(self, name: str | None = None, language: str = "english") -> None:
        self.name = name or camel_to_snake(self.__class__.__name__)
        self.language = language

    def to_string(
        self,
        data: InputT,
        *,
        examples: tuple[tuple[InputT, OutputT], ...] | None = None,
    ) -> str:
        """把 instruction + JSON Schema + 示例 + 输入拼成一段提示词。

        `examples` 显式传入时**覆盖** `self.examples`（供 `ato_string` 注入动态示例）。
        """
        parts = [self.instruction, ""]
        parts.append("请只输出符合以下 JSON Schema 的 JSON（不要用单引号、不要加解释）：")
        parts.append(json.dumps(schema_of(self.output_model), ensure_ascii=False))
        chosen = self.examples if examples is None else examples
        if chosen:
            parts.append("示例：")
            for i, (inp, out) in enumerate(chosen, 1):
                parts.append(f"输入 {i}: {json.dumps(_jsonable(inp), ensure_ascii=False)}")
                parts.append(f"输出 {i}: {json.dumps(_jsonable(out), ensure_ascii=False)}")
        parts.append("现在处理以下输入：")
        parts.append(json.dumps(to_dict(data), ensure_ascii=False))
        parts.append("输出：")
        return "\n".join(parts)

    async def ato_string(
        self,
        data: InputT,
        *,
        k: int = 3,
        threshold: float = 0.7,
    ) -> str:
        """按**当前输入**检索最相似的动态示例后拼提示词（没有 store 则等同 `to_string`）。

        静态 `self.examples` 与检索结果合并（动态在前、去重），总数不超过 `k + len(self.examples)`。
        相似度低于 `threshold` 的示例不注入——塞不相关的示例比不塞更差。
        """
        if self.example_store is None:
            return self.to_string(data)
        found = await self.example_store.nearest(to_dict(data), k=k, threshold=threshold)
        merged: list[tuple[InputT, OutputT]] = list(self.examples)
        seen = {json.dumps(_jsonable(inp), sort_keys=True, ensure_ascii=False) for inp, _ in merged}
        for inp, out in found:
            key = json.dumps(dict(inp), sort_keys=True, ensure_ascii=False)
            if key in seen:
                continue
            seen.add(key)
            merged.insert(0, (inp, out))  # type: ignore[arg-type]  # 动态示例优先展示
        return self.to_string(data, examples=tuple(merged))

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(name={self.name}, language={self.language})"
