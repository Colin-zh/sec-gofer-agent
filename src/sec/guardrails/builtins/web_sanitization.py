"""Web 清洗 validator：检测并清除 XSS 脚本（script 标签 / javascript: / on* 事件）。"""

from __future__ import annotations

import re

from sec.guardrails.validator import ValidationResult, Validator
from sec.runtime.hooks import Event

_XSS_RE = re.compile(r"<\s*/?\s*script|javascript:|on\w+\s*=", re.IGNORECASE)


class WebSanitization(Validator):
    """检查 text 是否含 XSS 脚本，失败时清除（fix）。

    Examples:
        # 正常（无 XSS）
        await WebSanitization().validate("正常文本")
        # 失败（含 script 标签，fixed 清除）
        await WebSanitization().validate("<script>alert(1)</script>")
        # 边界（仅开标签也检出）
        await WebSanitization().validate("<script>")
    """

    use_cases = ("codegen", "rag")
    risk_categories = ("code_exploits",)
    infra = ("rules",)
    content_types = ("code",)
    on_fail = "fix"
    on = (Event.MESSAGE_END, Event.TOOL_RESULT)

    async def validate(self, text: str, **config) -> ValidationResult:
        if _XSS_RE.search(text) is None:
            return self._pass()
        return self._fail(
            reason="检测到 XSS 脚本",
            fixed=_XSS_RE.sub("", text),
        )
