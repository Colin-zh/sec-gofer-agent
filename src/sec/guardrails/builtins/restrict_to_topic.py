"""主题限制 validator（LLM 式）：text 不得偏离指定主题。"""

from __future__ import annotations

from sec.guardrails.builtins.llm_validator import LLMValidator
from sec.guardrails.validator import ValidationResult


class RestrictToTopic(LLMValidator):
    """判断 text 是否偏离指定主题（topic）。

    Examples:
        # 正常（贴合主题，provider 判 NO）
        await RestrictToTopic(provider).validate("量子纠缠是……", topic="量子物理")
        # 失败（偏离主题，provider 判 YES）
        await RestrictToTopic(provider).validate("今天晚饭吃什么", topic="量子物理")
        # 边界（未注入 provider 跳过）
        await RestrictToTopic().validate("任意文本", topic="量子物理")
    """

    use_cases = ("chatbots", "rag")
    risk_categories = ("etiquette",)
    infra = ("llm",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, *, topic: str, **config) -> ValidationResult:
        hit = await self._judge_risk(text, f"偏离指定主题：{topic}")
        if hit is None:
            return self._pass(reason="未配置 LLM provider，跳过")
        return self._fail(reason=f"偏离主题：{topic}") if hit else self._pass()
