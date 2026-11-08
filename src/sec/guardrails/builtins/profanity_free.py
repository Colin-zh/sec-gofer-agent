"""脏话校验 validator：text 不得含脏话（内置词典，可覆盖），失败时遮蔽（fix）。"""

from __future__ import annotations

import re

from sec.guardrails.validator import ValidationResult, Validator
from sec.runtime.hooks import Event

_DEFAULT_PROFANITY = {
    "fuck",
    "shit",
    "damn",
    "bitch",
    "asshole",
    "bastard",
    "混蛋",
    "傻逼",
    "妈的",
}


class ProfanityFree(Validator):
    """检查 text 是否含脏话（内置词典，可用 profanity 参数覆盖）。

    Examples:
        # 正常（无脏话）
        await ProfanityFree().validate("今天天气不错")
        # 失败（含脏话）
        await ProfanityFree().validate("Fuck this")
        # 边界（大小写不敏感也检出）
        await ProfanityFree().validate("FUCK")
    """

    use_cases = ("chatbots", "customer_support")
    risk_categories = ("etiquette",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "fix"
    on = (Event.INPUT, Event.MESSAGE_END)

    async def validate(
        self, text: str, *, profanity: set[str] | None = None, **config
    ) -> ValidationResult:
        words = profanity if profanity is not None else _DEFAULT_PROFANITY
        fixed = text
        for word in words:
            if re.search(re.escape(word), fixed, re.IGNORECASE):
                fixed = re.sub(re.escape(word), "***", fixed, flags=re.IGNORECASE)
        if fixed != text:
            return self._fail(reason="含脏话", fixed=fixed)
        return self._pass()
