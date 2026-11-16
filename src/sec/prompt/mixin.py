"""PromptMixin：让「拥有 prompt」的对象支持按名发现/替换。

是 mixin 而非基类：因为「拥有 prompt」是正交能力，横跨指标 / 测试集 / 优化器
等多条互不相关的继承树，谁需要谁挂。

设计文档：docs/notes/SecGoferAgent/prompt/提示词总览.md
"""

from __future__ import annotations

import inspect
import typing as t

from sec.prompt.base import Prompt, SchemaPrompt

__all__ = ["PromptMixin"]

_PROMPT_TYPES = (Prompt, SchemaPrompt)


class PromptMixin:
    """按名字反射发现实例上的 prompt 组件，支持替换（评分逻辑不动，只换提示词）。"""

    name: str = ""

    def _prompt_members(self) -> dict[str, t.Any]:
        out: dict[str, t.Any] = {}
        for key, value in inspect.getmembers(self):
            if isinstance(value, _PROMPT_TYPES):
                out[key] = value
        return out

    def get_prompts(self) -> dict[str, t.Any]:
        return {v.name: v for v in self._prompt_members().values()}

    def set_prompts(self, **prompts: t.Any) -> None:
        name_to_var = {v.name: k for k, v in self._prompt_members().items()}
        for name, value in prompts.items():
            if name not in name_to_var:
                raise ValueError(f"没有名为 {name!r} 的 prompt，可用: {sorted(name_to_var)}")
            if not isinstance(value, _PROMPT_TYPES):
                raise ValueError(f"prompt {name!r} 必须是 Prompt / SchemaPrompt 实例")
            setattr(self, name_to_var[name], value)
