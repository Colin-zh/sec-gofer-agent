"""工具注册表。

按唯一名称管理工具绑定，提供模型所需的规范（specs）。
只负责登记、查找、提供规范；校验、授权、执行由运行时统一派发。
"""

from __future__ import annotations

from .tool import Tool, ToolSpec


class ToolRegistry:
    """按唯一名称管理工具绑定。"""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        """登记工具；名称重复时抛 ValueError。"""
        name = tool.spec.name
        if name in self._tools:
            raise ValueError(f"tool {name!r} is already registered")
        self._tools[name] = tool

    def get(self, name: str) -> Tool | None:
        """按名称查找，未登记时返回 None。"""
        return self._tools.get(name)

    @property
    def tools(self) -> tuple[Tool, ...]:
        """注册顺序的工具列表。"""
        return tuple(self._tools.values())

    def specs(self) -> list[ToolSpec]:
        """模型可见的工具规范列表。"""
        return [tool.spec for tool in self._tools.values()]
