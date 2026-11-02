"""子串校验 validator：text 必须含指定子串。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator


class ContainsString(Validator):
    """检查 text 是否含指定子串。

    Examples:
        # 正常（含子串）
        await ContainsString().validate("hello world", substring="world")
        # 失败（不含子串）
        await ContainsString().validate("hello world", substring="foo")
        # 边界（空子串恒含，通过）
        await ContainsString().validate("hello", substring="")
    """

    use_cases = ()
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, *, substring: str, **config) -> ValidationResult:
        if substring in text:
            return self._pass()
        return self._fail(reason=f"不含子串：{substring!r}")
