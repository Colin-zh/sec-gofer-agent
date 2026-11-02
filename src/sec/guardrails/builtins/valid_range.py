"""数值范围校验 validator：value 必须在 min/max 之间。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator


class ValidRange(Validator):
    """检查数值是否在 [min, max] 范围内。

    Examples:
        # 正常（在范围内）
        await ValidRange().validate("42", min=0, max=100)
        # 失败（大于 max）
        await ValidRange().validate("200", min=0, max=100)
        # 边界（等于 max 通过；非数值失败）
        await ValidRange().validate("100", min=0, max=100)
        await ValidRange().validate("abc", min=0, max=100)
    """

    use_cases = ("structured_data", "text2sql")
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("integer", "float")
    on_fail = "reject"

    async def validate(
        self, text: str, *, min: float | None = None, max: float | None = None, **config
    ) -> ValidationResult:
        try:
            value = float(text)
        except (TypeError, ValueError):
            return self._fail(reason="不是有效数值")
        if min is not None and value < min:
            return self._fail(reason=f"数值小于 {min}")
        if max is not None and value > max:
            return self._fail(reason=f"数值大于 {max}")
        return self._pass()
