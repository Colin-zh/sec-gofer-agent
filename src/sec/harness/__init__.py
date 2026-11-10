"""Harness：把 Agent 作为可版本化的目录加载。

规则见 `docs/notes/SecGoferAgent/evaluation/harness.md`。

推荐从具体模块导入，避免拉起 PyYAML：

    from sec.harness.loader import load_all

顶层导出只为方便：

    from sec import harness
    agents = harness.load_all("src/sec/harness")
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sec.harness.loader import HarnessError, LoadedAgent, RuntimeConfig, load_agent, load_all

__all__ = ["HarnessError", "LoadedAgent", "RuntimeConfig", "load_agent", "load_all"]

_LAZY = frozenset(__all__)


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        from sec.harness import loader

        return getattr(loader, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(_LAZY)
