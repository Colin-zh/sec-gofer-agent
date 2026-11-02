"""正则匹配 validator：匹配成功才通过。"""

from __future__ import annotations

import re

from sec.guardrails.validator import ValidationResult, Validator


class RegexMatch(Validator):
    """正则匹配：匹配成功才通过。

    Examples:
        # 正常（匹配通过）
        await RegexMatch().validate("13800138000", pattern=r"^\\d{11}$")
        # 失败（不匹配）
        await RegexMatch().validate("abc", pattern=r"^\\d{11}$")
        # 边界（空串不匹配）
        await RegexMatch().validate("", pattern=r"^\\d{11}$")
    """

    use_cases = ()
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, *, pattern: str, **config) -> ValidationResult:
        if re.search(pattern, text):
            return self._pass()
        return self._fail(reason="正则不匹配")
