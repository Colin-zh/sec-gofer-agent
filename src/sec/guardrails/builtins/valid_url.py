"""URL 校验 validator：text 必须是语法合法的 URL。"""

from __future__ import annotations

from urllib.parse import urlparse

from sec.guardrails.validator import ValidationResult, Validator


class ValidURL(Validator):
    """检查 text 是否是语法合法的 URL（含 scheme + netloc）。

    Examples:
        # 正常（含 scheme + netloc）
        await ValidURL().validate("https://example.com/path")
        # 失败（不是 URL）
        await ValidURL().validate("not a url")
        # 边界（空串无 scheme/netloc，失败）
        await ValidURL().validate("")
    """

    use_cases = ()
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        parsed = urlparse(text)
        if parsed.scheme and parsed.netloc:
            return self._pass()
        return self._fail(reason="不是合法 URL")
