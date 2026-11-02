"""事实性溯源 validator（LLM 式）：text 不得无事实依据。"""

from __future__ import annotations

from sec.guardrails.builtins.llm_validator import LLMValidator
from sec.guardrails.validator import ValidationResult


class ProvenanceLLM(LLMValidator):
    """判断 text 是否无事实依据或与证据矛盾。

    Examples:
        # 正常（有依据，provider 判 NO）
        await ProvenanceLLM(provider).validate("水在 100°C 沸腾（标准大气压）")
        # 失败（无依据，provider 判 YES）
        await ProvenanceLLM(provider).validate("月球是由奶酪构成的")
        # 边界（未注入 provider 跳过）
        await ProvenanceLLM().validate("任意文本")
    """

    use_cases = ("rag", "summarization")
    risk_categories = ("factuality",)
    infra = ("llm",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        hit = await self._judge_risk(text, "无事实依据、凭空捏造或与已知证据矛盾")
        if hit is None:
            return self._pass(reason="未配置 LLM provider，跳过")
        return self._fail(reason="无事实依据") if hit else self._pass()
