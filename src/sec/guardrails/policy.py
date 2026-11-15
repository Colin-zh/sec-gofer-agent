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
    """默认策略：read_only 或非破坏性工具放行，破坏性工具审批（ask）。"""

    def evaluate(
        self, tool_name: str, arguments: dict, annotations: ToolAnnotations | None
    ) -> PolicyDecision:
        if annotations is not None:
            if annotations.read_only:
                return PolicyDecision(action="allow")
            if not annotations.destructive:
                # **非破坏性但非只读**（如 `transfer_to_*` handoff：控制流转移，
                # 不写数据）。它不能并行执行（会抛 `HandoffSignal`），但也不危险，
                # 不该被审批挂住 —— 否则交接永远停在「等审批」里。
                return PolicyDecision(action="allow")
        return PolicyDecision(action="ask", reason="危险操作需人工审批")
