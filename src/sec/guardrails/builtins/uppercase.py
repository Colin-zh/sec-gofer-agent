"""大写校验 validator：text 必须全大写。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator


class Uppercase(Validator):
    """检查 text 是否全大写。

    Examples:
        # 正常（全大写）
        await Uppercase().validate("HELLO WORLD")
        # 失败（含小写）
        await Uppercase().validate("Hello World")
        # 边界（无字母通过）
        await Uppercase().validate("12345")
    """

    use_cases = ()
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        if text == text.upper():
            return self._pass()
        return self._fail(reason="含小写字符")
