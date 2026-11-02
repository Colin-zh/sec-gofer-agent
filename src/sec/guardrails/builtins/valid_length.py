"""长度校验 validator：min/max 边界。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator


class ValidLength(Validator):
    """长度校验：min/max 边界。

    Examples:
        # 正常（长度在范围内）
        await ValidLength().validate("hello", min=1, max=10)
        # 失败（超过 max）
        await ValidLength().validate("hello world", max=5)
        # 边界（等于 max 通过）
        await ValidLength().validate("hello", max=5)
    """

    use_cases = ()
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(
        self, text: str, *, min: int | None = None, max: int | None = None, **config
    ) -> ValidationResult:
        length = len(text)
        if min is not None and length < min:
            return self._fail(reason=f"长度小于 {min}")
        if max is not None and length > max:
            return self._fail(reason=f"长度超过 {max}")
        return self._pass()
