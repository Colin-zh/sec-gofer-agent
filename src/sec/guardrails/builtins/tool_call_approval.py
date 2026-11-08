"""工具审批 validator（HITL）：policy 建模为 on=(tool_call,) 的 validator。"""

from __future__ import annotations

from sec.guardrails.policy import ApprovalPolicy, ReadOnlyApprovalPolicy
from sec.guardrails.validator import ValidationResult, Validator
from sec.runtime.hooks import Event
from sec.tools.tool import ToolAnnotations


class ToolCallApproval(Validator):
    """危险工具审批（HITL）。

    Examples:
        # allow（read_only 工具，通过）
        await ToolCallApproval().validate(
            "get_weather", arguments={}, annotations=ToolAnnotations(read_only=True)
        )
        # deny（policy 返回 deny，显式覆盖为 reject）
        # ask（非 read_only 工具，取类属性 on_fail="ask" → 挂起）
        await ToolCallApproval().validate(
            "bash", arguments={}, annotations=ToolAnnotations(read_only=False)
        )
    """

    on = (Event.TOOL_CALL,)
    on_fail = "ask"  # 默认挂起等审批
    use_cases = ("chatbots", "customer_support")
    risk_categories = ("data_leakage",)
    infra = ("na",)
    content_types = ()

    def __init__(self, policy: ApprovalPolicy | None = None):
        self.policy = policy or ReadOnlyApprovalPolicy()

    async def validate(
        self,
        text: str,
        *,
        arguments: dict | None = None,
        annotations: ToolAnnotations | None = None,
        **config,
    ) -> ValidationResult:
        decision = self.policy.evaluate(text, arguments or {}, annotations)
        if decision.action == "allow":
            return self._pass()
        if decision.action == "deny":
            return self._fail(reason=decision.reason, on_fail="reject")
        return self._fail(reason=decision.reason)  # 取类属性 on_fail="ask"
