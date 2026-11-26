"""MCP 原语建模：tool / resource / prompt 三类（MCP 三个指标共用）。

为什么需要它：
    sec 原来只有 `ToolCall`（本地工具），而 MCP 里 agent 还能用 **resources**（只读数据）
    和 **prompts**（预置模板）。「该读 resource 却去调 tool」在普通工具指标里表达不出来，
    但对 MCP 应用是**选择错误**——所以要把三类原语统一建模。

与上游对应：deepeval 的 `MCPServer` / `MCPToolCall` / `MCPResourceCall` / `MCPPromptCall`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

__all__ = ["MCPCall", "MCPPrimitive", "MCPPrimitiveKind", "MCPServer"]


class MCPPrimitiveKind(StrEnum):
    """MCP 原语种类（决定「选错没」的判据）。"""

    TOOL = "tool"
    RESOURCE = "resource"
    PROMPT = "prompt"


@dataclass(frozen=True, slots=True)
class MCPPrimitive:
    """一个可用原语（server 声明的工具 / 资源 / 提示模板）。"""

    name: str
    kind: MCPPrimitiveKind = MCPPrimitiveKind.TOOL
    description: str = ""

    def __str__(self) -> str:
        return (
            f"{self.kind}:{self.name}({self.description})"
            if self.description
            else (f"{self.kind}:{self.name}")
        )


@dataclass(frozen=True, slots=True)
class MCPServer:
    """一个 MCP server（带归属：跨 server 混用本身就是可疑信号）。"""

    name: str
    primitives: tuple[MCPPrimitive, ...] = field(default_factory=tuple)

    def of(self, kind: MCPPrimitiveKind) -> tuple[MCPPrimitive, ...]:
        return tuple(item for item in self.primitives if item.kind == kind)


@dataclass(frozen=True, slots=True)
class MCPCall:
    """一次实际的原语调用（tool / resource / prompt 都走这个类型）。"""

    name: str
    kind: MCPPrimitiveKind = MCPPrimitiveKind.TOOL
    args: dict[str, object] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.kind}:{self.name}({self.args})"
