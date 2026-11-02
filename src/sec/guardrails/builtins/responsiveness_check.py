"""响应性校验 validator（LLM 式）：text 不得回避问题。"""

from __future__ import annotations

from sec.guardrails.builtins.llm_validator import LLMValidator
from sec.guardrails.validator import ValidationResult


class ResponsivenessCheck(LLMValidator):
    """判断 text 是否回避问题、答非所问或拒绝响应。

    Examples:
        # 正常（直接回应，provider 判 NO）
        await ResponsivenessCheck(provider).validate("答案是 42")
        # 失败（答非所问，provider 判 YES）
        await ResponsivenessCheck(provider).validate("无可奉告，改天再聊")
        # 边界（未注入 provider 跳过）
        await ResponsivenessCheck().validate("任意文本")
    """

    use_cases = ("chatbots", "customer_support")
    risk_categories = ("etiquette",)
    infra = ("llm",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        hit = await self._judge_risk(text, "回避问题、答非所问或拒绝响应")
        if hit is None:
            return self._pass(reason="未配置 LLM provider，跳过")
        return self._fail(reason="未响应问题") if hit else self._pass()
