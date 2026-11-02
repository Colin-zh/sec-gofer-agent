"""URL 存在校验 validator：text 必须含 URL。"""

from __future__ import annotations

import re

from sec.guardrails.validator import ValidationResult, Validator

_URL_RE = re.compile(r"https?://\S+")


class HasURL(Validator):
    """检查 text 是否含 URL。

    Examples:
        # 正常（含 URL）
        await HasURL().validate("见 https://example.com")
        # 失败（不含 URL）
        await HasURL().validate("纯文本")
        # 边界（空串不含，失败）
        await HasURL().validate("")
    """

    use_cases = ()
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        if _URL_RE.search(text):
            return self._pass()
        return self._fail(reason="不含 URL")
