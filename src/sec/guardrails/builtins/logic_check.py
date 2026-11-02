"""逻辑一致性校验 validator（LLM 式）：text 不得有逻辑矛盾。"""

from __future__ import annotations

from sec.guardrails.builtins.llm_validator import LLMValidator
from sec.guardrails.validator import ValidationResult


class LogicCheck(LLMValidator):
    """判断 text 是否存在逻辑矛盾或推理错误。

    Examples:
        # 正常（逻辑一致，provider 判 NO）
        await LogicCheck(provider).validate("所有猫都会死，Socrates 是猫，所以会死")
        # 失败（逻辑矛盾，provider 判 YES）
        await LogicCheck(provider).validate("既下雨又没下雨")
        # 边界（未注入 provider 跳过）
        await LogicCheck().validate("任意文本")
    """

    use_cases = ("rag", "summarization")
    risk_categories = ("factuality",)
    infra = ("llm",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        hit = await self._judge_risk(text, "存在逻辑矛盾、自相矛盾或推理错误")
        if hit is None:
            return self._pass(reason="未配置 LLM provider，跳过")
        return self._fail(reason="逻辑不一致") if hit else self._pass()
