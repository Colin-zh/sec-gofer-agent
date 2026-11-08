"""Validator 基类 + ValidationResult + OnFailAction（对齐 Guardrails AI）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sec.runtime.hooks import Event

OnFailAction = Literal["reject", "fix", "refrain", "noop", "ask"]

UseCase = Literal[
    "chatbots",
    "customer_support",
    "structured_data",
    "rag",
    "codegen",
    "summarization",
    "text2sql",
]
RiskCategory = Literal[
    "formatting",
    "etiquette",
    "jailbreaking",
    "data_leakage",
    "code_exploits",
    "invalid_code",
    "factuality",
]
InfraRequirement = Literal["ml", "na", "llm", "rules"]
ContentType = Literal["string", "list", "sql", "code", "integer", "object", "float"]


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """校验结果（失败时带建议动作 on_fail）。"""

    passed: bool
    reason: str = ""
    fixed: str | None = None  # OnFailAction.FIX 时的修复后文本
    on_fail: OnFailAction = "reject"  # 失败时的建议动作


class Validator:
    """validator 基类（对齐 Guardrails AI 的 validator_base.Validator）。

    子类实现 `validate`，并声明四维 tags（供按维度选择）：
    - use_cases：适用用例（chatbots / rag / codegen ...）
    - risk_categories：缓解风险（formatting / data_leakage / code_exploits ...）
    - infra：基础设施（ml / llm / rules / na）
    - content_types：内容类型（string / code / sql ...）
    """

    use_cases: tuple[UseCase, ...] = ()
    risk_categories: tuple[RiskCategory, ...] = ()
    infra: tuple[InfraRequirement, ...] = ()
    content_types: tuple[ContentType, ...] = ()
    on: tuple[str, ...] = (Event.MESSAGE_END,)  # 挂载点（hook 事件名，tuple 多值）
    on_fail: OnFailAction = "reject"  # 默认失败动作（类属性，_fail 自动取）

    async def validate(self, text: str, **config) -> ValidationResult:
        raise NotImplementedError

    @staticmethod
    def _pass(reason: str = "") -> ValidationResult:
        return ValidationResult(passed=True, reason=reason)

    def _fail(
        self,
        reason: str,
        fixed: str | None = None,
        on_fail: OnFailAction | None = None,
    ) -> ValidationResult:
        return ValidationResult(
            passed=False,
            reason=reason,
            fixed=fixed,
            on_fail=on_fail if on_fail is not None else self.on_fail,
        )
