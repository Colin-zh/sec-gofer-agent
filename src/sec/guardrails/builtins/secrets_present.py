"""密钥检测 validator：api key/password/secret/token，失败时遮蔽（fix）。"""

from __future__ import annotations

import re

from sec.agent.hooks import Event
from sec.guardrails.validator import ValidationResult, Validator

_SECRET_RE = re.compile(r"(?i)\b(?:api[_-]?key|password|secret|access[_-]?token)\s*[:=]\s*\S+")


class SecretsPresent(Validator):
    """密钥检测：api key/password/secret/token，失败时遮蔽（fix）。

    Examples:
        # 正常（无密钥）
        await SecretsPresent().validate("今天天气不错")
        # 失败（含密钥，fixed 遮蔽）
        await SecretsPresent().validate("api_key=sk-123456")
        # 边界（只有键名无值，不匹配）
        await SecretsPresent().validate("password=")
    """

    use_cases = ()
    risk_categories = ("data_leakage",)
    infra = ("rules",)
    content_types = ("string", "code")
    on_fail = "fix"
    on = (Event.INPUT, Event.MESSAGE_END, Event.TOOL_RESULT)

    async def validate(self, text: str, **config) -> ValidationResult:
        if _SECRET_RE.search(text) is None:
            return self._pass()
        return self._fail(
            reason="检测到密钥",
            fixed=_SECRET_RE.sub("[REDACTED]", text),
        )
