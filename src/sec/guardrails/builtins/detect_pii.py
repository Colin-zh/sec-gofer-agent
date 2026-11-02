"""PII 检测 validator：手机/邮箱/身份证，失败时遮蔽（fix）。"""

from __future__ import annotations

import re

from sec.agent.hooks import Event
from sec.guardrails.validator import ValidationResult, Validator

_PII_RE = re.compile(
    r"(?:\+?86[- ]?)?1[3-9]\d{9}"  # 手机号
    r"|\b[\w.-]+@[\w.-]+\.\w+\b"  # 邮箱
    r"|\b\d{17}[\dXx]\b"  # 身份证
)


class DetectPII(Validator):
    """PII 检测：手机/邮箱/身份证，失败时遮蔽（fix）。

    Examples:
        # 正常（无 PII）
        await DetectPII().validate("今天天气不错")
        # 失败（含手机号，fixed 遮蔽）
        await DetectPII().validate("电话 13800138000")
        # 边界（10 位数字不是 11 位手机号，通过）
        await DetectPII().validate("1380013800")
    """

    use_cases = ("chatbots", "customer_support", "rag", "summarization")
    risk_categories = ("data_leakage",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "fix"
    on = (Event.INPUT, Event.MESSAGE_END, Event.TOOL_RESULT)

    async def validate(self, text: str, **config) -> ValidationResult:
        if _PII_RE.search(text) is None:
            return self._pass()
        return self._fail(
            reason="检测到个人敏感信息",
            fixed=_PII_RE.sub("[REDACTED]", text),
        )
