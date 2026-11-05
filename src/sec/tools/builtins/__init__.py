"""builtins 子包 —— 内置工具集（对齐 pi）。"""

from __future__ import annotations

from sec.tools.builtins.bash import bash
from sec.tools.builtins.edit import edit
from sec.tools.builtins.find import find
from sec.tools.builtins.grep import grep
from sec.tools.builtins.ls import ls
from sec.tools.builtins.read import read
from sec.tools.builtins.skill import make_skill_tool
from sec.tools.builtins.write import write
from sec.tools.registry import ToolRegistry

__all__ = [
    "read",
    "ls",
    "grep",
    "find",
    "bash",
    "write",
    "edit",
    "make_skill_tool",
    "register_all",
]

_BUILTIN_TOOLS = (read, ls, grep, find, bash, write, edit)


def register_all(registry: ToolRegistry) -> ToolRegistry:
    """把 7 个内置工具注册进 registry（返回同一 registry 便于链式）。

    `make_skill_tool` 不在这里：它需要调用方注入技能来源，是工厂而非现成工具。
    """
    for t in _BUILTIN_TOOLS:
        registry.register(t)
    return registry
