"""后缀校验 validator：text 必须以指定后缀结尾。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator


class EndsWith(Validator):
    """检查 text 是否以指定后缀结尾。

    Examples:
        # 正常（后缀匹配）
        await EndsWith().validate("report.pdf", suffix=".pdf")
        # 失败（后缀不匹配）
        await EndsWith().validate("report.docx", suffix=".pdf")
        # 边界（空后缀恒匹配，通过）
        await EndsWith().validate("any", suffix="")
    """

    use_cases = ()
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, *, suffix: str, **config) -> ValidationResult:
        if text.endswith(suffix):
            return self._pass()
        return self._fail(reason=f"不以 {suffix!r} 结尾")
