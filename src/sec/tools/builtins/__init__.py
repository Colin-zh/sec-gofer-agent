"""builtins 子包 —— 内置工具集（对齐 pi）。

内置工具**默认全加载**（`Agent()` 自带 7 个），不需要每次手动声明。
`Agent(read_only=True)` 收窄到只读的 4 个（`read` / `ls` / `grep` / `find`）。
破坏性工具（`bash` / `write` / `edit`）靠护栏的审批闸门拦，不靠不给。
"""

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
from sec.tools.tool import Tool

__all__ = [
    "read",
    "ls",
    "grep",
    "find",
    "bash",
    "write",
    "edit",
    "make_skill_tool",
    "BUILTIN_TOOLS",
    "READ_ONLY_BUILTINS",
    "ALL_BUILTINS",
    "resolve_builtins",
    "register_all",
]

# 名字 → 工具（供 resolve_builtins 按档位取）
BUILTIN_TOOLS: dict[str, Tool] = {t.spec.name: t for t in (read, ls, grep, find, bash, write, edit)}

# 只读工具：默认加载（看得到，改不了）
READ_ONLY_BUILTINS: tuple[str, ...] = tuple(
    name for name, t in BUILTIN_TOOLS.items() if t.annotations.read_only
)

# 全部内置工具（含 bash / write / edit —— 破坏性，需显式开启）
ALL_BUILTINS: tuple[str, ...] = tuple(BUILTIN_TOOLS)


def resolve_builtins(spec: bool | tuple[str, ...]) -> tuple[Tool, ...]:
    """把档位（`READ_ONLY_BUILTINS` / `ALL_BUILTINS` / 自定义名字元组）解析成工具。

    - `True` → 只读工具（保留给旧调用方；等价 `READ_ONLY_BUILTINS`）
    - `False` → 不加载任何内置工具
    - `("read", "bash")` → 按名字挑

    未知名字抛 `ValueError`（早失败，而不是运行时缺工具）。
    """
    if spec is False:
        return ()
    if spec is True:
        return tuple(BUILTIN_TOOLS[name] for name in READ_ONLY_BUILTINS)
    unknown = [name for name in spec if name not in BUILTIN_TOOLS]
    if unknown:
        raise ValueError(f"unknown builtin tool(s): {unknown}; available: {sorted(BUILTIN_TOOLS)}")
    return tuple(BUILTIN_TOOLS[name] for name in dict.fromkeys(spec))


def register_all(registry: ToolRegistry) -> ToolRegistry:
    """把 7 个内置工具全注册进 registry（返回同一 registry 便于链式）。

    `make_skill_tool` 不在这里：它需要调用方注入技能来源，是工厂而非现成工具。
    """
    for t in BUILTIN_TOOLS.values():
        registry.register(t)
    return registry
