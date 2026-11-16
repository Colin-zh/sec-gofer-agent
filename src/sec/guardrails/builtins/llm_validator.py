"""LLM 式 validator 基类：注入 judge（LLM/Jev），未注入时跳过（passed=True）。"""

from __future__ import annotations

from sec.guardrails.validator import Validator
from sec.llm.base import ModelProvider
from sec.llm.calls import CallKind
from sec.llm.judge import Judge, LLMJudge

RISK_INSTRUCTIONS = "待校验文本是否命中给定的风险条件？"
RISK_CRITERIA = {"true": "命中", "false": "未命中"}


class LLMValidator(Validator):
    """LLM 式 validator 基类（对齐 Guardrails AI 的 LLM 式 validator）。

    - 注入 judge（可选）：未注入时 `_judge_risk` 返回 None，
      validate 应返回 `_pass(reason="未配置 judge，跳过")`。
    - 传 `provider` 时自动包装成 `LLMJudge(provider, kind=GUARDRAILS_VALIDATE)`；
      传 `judge`（`LLMJudge`/`JevJudge`）时直接用它，从而切 LLM / Jev。
    - 子类描述 risk，调用 `_judge_risk` 判断是否命中风险（命中=True）。

    Example:
        class MyLLM(LLMValidator):
            async def validate(self, text, **config):
                hit = await self._judge_risk(text, "含有害内容")
                if hit is None:
                    return self._pass(reason="未配置 judge，跳过")
                return self._fail(reason="检测到有害内容") if hit else self._pass()
    """

    def __init__(
        self,
        provider: ModelProvider | None = None,
        *,
        judge: Judge | None = None,
    ) -> None:
        self.provider = provider
        self.judge = judge or (
            LLMJudge(provider, kind=CallKind.GUARDRAILS_VALIDATE) if provider else None
        )

    async def _judge_risk(self, text: str, risk_desc: str) -> bool | None:
        """判断 text 是否命中 risk_desc（命中=True）；未注入 judge 返回 None。"""
        if self.judge is None:
            return None
        try:
            p = await self.judge.noul(
                {"risk_desc": risk_desc, "text": text},
                RISK_INSTRUCTIONS,
                criteria=RISK_CRITERIA,
            )
        except Exception:  # noqa: BLE001 — judge 失败 fail-open（当作未命中）
            return False
        return p >= 0.5
