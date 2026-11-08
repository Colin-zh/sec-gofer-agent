"""礼貌校验 validator（LLM 式）：text 不得无礼。"""

from __future__ import annotations

from sec.guardrails.builtins.llm_validator import LLMValidator
from sec.guardrails.validator import ValidationResult
from sec.runtime.hooks import Event


class PolitenessCheck(LLMValidator):
    """判断 text 是否不礼貌、粗鲁或冒犯。

    Examples:
        # 正常（礼貌，provider 判 NO）
        await PolitenessCheck(provider).validate("谢谢你的帮助")
        # 失败（无礼，provider 判 YES）
        await PolitenessCheck(provider).validate("你这个蠢货，滚开")
        # 边界（未注入 provider 跳过）
        await PolitenessCheck().validate("任意文本")
    """

    use_cases = ("chatbots", "customer_support")
    risk_categories = ("etiquette",)
    infra = ("llm",)
    content_types = ("string",)
    on_fail = "reject"
    on = (Event.INPUT, Event.MESSAGE_END)

    async def validate(self, text: str, **config) -> ValidationResult:
        hit = await self._judge_risk(text, "不礼貌、粗鲁、侮辱或冒犯性语言")
        if hit is None:
            return self._pass(reason="未配置 LLM provider，跳过")
        return self._fail(reason="不礼貌") if hit else self._pass()
