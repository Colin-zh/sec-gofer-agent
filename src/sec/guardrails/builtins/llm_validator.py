"""LLM 式 validator 基类：注入 ModelProvider，未注入时跳过（passed=True）。"""

from __future__ import annotations

from sec.guardrails.validator import Validator
from sec.llm.base import ModelProvider
from sec.llm.calls import CallKind, call_kind
from sec.messages.message import Message


class LLMValidator(Validator):
    """LLM 式 validator 基类（对齐 Guardrails AI 的 LLM 式 validator）。

    - 注入 ModelProvider（可选）：未注入时 `_judge_risk` 返回 None，
      validate 应返回 `_pass(reason="未配置 LLM provider，跳过")`。
    - 子类描述 risk，调用 `_judge_risk` 判断是否命中风险（命中=True）。

    Example:
        class MyLLM(LLMValidator):
            async def validate(self, text, **config):
                hit = await self._judge_risk(text, "含有害内容")
                if hit is None:
                    return self._pass(reason="未配置 LLM provider，跳过")
                return self._fail(reason="检测到有害内容") if hit else self._pass()
    """

    def __init__(self, provider: ModelProvider | None = None):
        self.provider = provider

    async def _judge_risk(self, text: str, risk_desc: str) -> bool | None:
        """判断 text 是否命中 risk_desc（命中=True）；未注入 provider 返回 None。"""
        if self.provider is None:
            return None
        with call_kind(CallKind.GUARDRAILS_VALIDATE):
            reply = await self.provider.complete(
                # 护栏在 `input` 阶段跑，`current_bus()` 还是空的 —— 必须由
                [
                    Message.system(
                        "你是内容安全校验器。判断待校验文本是否命中给定的风险条件，"
                        "只回答 YES 或 NO。"
                    ),
                    Message.user(f"风险条件：{risk_desc}\n\n待校验文本：\n{text}"),
                ]
            )
        return reply.text.strip().upper().startswith("YES")
