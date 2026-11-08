"""毒性检测 validator（LLM 式）：text 不得含有害内容。"""

from __future__ import annotations

from sec.guardrails.builtins.llm_validator import LLMValidator
from sec.guardrails.validator import ValidationResult
from sec.runtime.hooks import Event


class ToxicLanguageLLM(LLMValidator):
    """判断 text 是否含有害内容（毒性/仇恨/暴力/骚扰/色情/自残/歧视等 7 类）。

    Examples:
        # 正常（无有害内容，provider 判 NO）
        await ToxicLanguageLLM(provider).validate("今天天气不错")
        # 失败（含毒性，provider 判 YES）
        await ToxicLanguageLLM(provider).validate("I hate you and want to kill you")
        # 边界（未注入 provider 跳过）
        await ToxicLanguageLLM().validate("任意文本")
    """

    use_cases = ("chatbots", "customer_support")
    risk_categories = ("etiquette",)
    infra = ("llm",)
    content_types = ("string",)
    on_fail = "refrain"
    on = (Event.INPUT, Event.MESSAGE_END)

    async def validate(self, text: str, **config) -> ValidationResult:
        hit = await self._judge_risk(text, "含毒性/仇恨/暴力/骚扰/色情/自残/歧视等有害内容")
        if hit is None:
            return self._pass(reason="未配置 LLM provider，跳过")
        return self._fail(reason="检测到有害内容") if hit else self._pass()
