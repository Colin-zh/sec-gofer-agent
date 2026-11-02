"""小写校验 validator：text 必须全小写。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator


class Lowercase(Validator):
    """检查 text 是否全小写。

    Examples:
        # 正常（全小写）
        await Lowercase().validate("hello world")
        # 失败（含大写）
        await Lowercase().validate("Hello World")
        # 边界（无字母通过）
        await Lowercase().validate("12345")
    """

    use_cases = ()
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        if text == text.lower():
            return self._pass()
        return self._fail(reason="含大写字符")
