"""标准评分 validator（LLM 式）：text 必须符合给定标准。"""

from __future__ import annotations

from sec.guardrails.builtins.llm_validator import LLMValidator
from sec.guardrails.validator import ValidationResult


class LLMCritic(LLMValidator):
    """按给定标准（criteria）判断 text 是否符合。

    Examples:
        # 正常（符合标准，provider 判 NO）
        await LLMCritic(provider).validate("1+1=2", criteria="数学计算正确")
        # 失败（不符合标准，provider 判 YES）
        await LLMCritic(provider).validate("1+1=3", criteria="数学计算正确")
        # 边界（未注入 provider 跳过）
        await LLMCritic().validate("任意文本", criteria="数学计算正确")
    """

    use_cases = ("rag", "summarization")
    risk_categories = ("factuality",)
    infra = ("llm",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, *, criteria: str, **config) -> ValidationResult:
        hit = await self._judge_risk(text, f"不符合标准：{criteria}")
        if hit is None:
            return self._pass(reason="未配置 LLM provider，跳过")
        return self._fail(reason=f"不符合标准：{criteria}") if hit else self._pass()
