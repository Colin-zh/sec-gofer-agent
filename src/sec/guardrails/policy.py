"""审批与安全策略（HITL）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from sec.tools.tool import ToolAnnotations


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """审批决策。"""

    action: Literal["allow", "ask", "deny"]
    reason: str = ""


class ApprovalPolicy(Protocol):
    """危险操作审批策略。"""

    def evaluate(
        self, tool_name: str, arguments: dict, annotations: ToolAnnotations | None
    ) -> PolicyDecision: ...


class ReadOnlyApprovalPolicy:
    """默认策略：read_only 工具放行，非 read_only 工具审批（ask）。"""

    def evaluate(
        self, tool_name: str, arguments: dict, annotations: ToolAnnotations | None
    ) -> PolicyDecision:
        if annotations is not None and annotations.read_only:
            return PolicyDecision(action="allow")
        return PolicyDecision(action="ask", reason="危险操作需人工审批")
