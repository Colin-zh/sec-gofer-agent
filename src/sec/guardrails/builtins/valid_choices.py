"""选择集校验 validator：text 必须在 choices 列表里。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator


class ValidChoices(Validator):
    """检查 text 是否在允许的选择集内。

    Examples:
        # 正常（在选择集内）
        await ValidChoices().validate("red", choices=["red", "green"])
        # 失败（不在选择集内）
        await ValidChoices().validate("yellow", choices=["red", "green"])
        # 边界（空串 + 空选择集，失败）
        await ValidChoices().validate("", choices=[])
    """

    use_cases = ("structured_data", "rag")
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string", "list")
    on_fail = "reject"

    async def validate(self, text: str, *, choices: list[str], **config) -> ValidationResult:
        if text in choices:
            return self._pass()
        return self._fail(reason=f"不在允许的选择集内：{choices}")
