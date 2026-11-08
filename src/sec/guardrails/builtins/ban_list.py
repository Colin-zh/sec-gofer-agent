"""禁词校验 validator：text 不得含禁词列表中的词。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator
from sec.runtime.hooks import Event


class BanList(Validator):
    """检查 text 是否含禁词列表中的词。

    Examples:
        # 正常（无禁词）
        await BanList().validate("正常文本", banned_words=["违禁词"])
        # 失败（含禁词）
        await BanList().validate("含违禁词", banned_words=["违禁词"])
        # 边界（空禁词列表恒通过）
        await BanList().validate("任意", banned_words=[])
    """

    use_cases = ("chatbots", "customer_support")
    risk_categories = ("etiquette",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "fix"
    on = (Event.INPUT, Event.MESSAGE_END)

    async def validate(self, text: str, *, banned_words: list[str], **config) -> ValidationResult:
        fixed = text
        for word in banned_words:
            if word in fixed:
                fixed = fixed.replace(word, "***")
        if fixed != text:
            return self._fail(reason="含禁词", fixed=fixed)
        return self._pass()
