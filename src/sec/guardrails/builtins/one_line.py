"""单行校验 validator：text 必须不含换行。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator


class OneLine(Validator):
    """检查 text 是否单行（不含换行）。

    Examples:
        # 正常（单行）
        await OneLine().validate("hello world")
        # 失败（含换行）
        await OneLine().validate("hello\\nworld")
        # 边界（空串单行，通过）
        await OneLine().validate("")
    """

    use_cases = ()
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        if "\n" in text:
            return self._fail(reason="含多行")
        return self._pass()
