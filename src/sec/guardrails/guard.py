"""Guard 门面：组合 validator。"""

from __future__ import annotations

from collections.abc import Sequence

from sec.guardrails.validator import OnFailAction, ValidationResult, Validator


class Guard:
    """护栏门面（对齐 Guardrails AI 的 Guard().use(...)）。"""

    def __init__(self, validators: Sequence[Validator] = ()) -> None:
        # `validators=` 是对齐 Guardrails-AI `Guard([...])` 的入口；不收下就静默丢配置
        self._validators: list[tuple[Validator, OnFailAction | None, dict]] = [
            (validator, None, {}) for validator in validators
        ]

    def use(
        self, validator: Validator | type[Validator], on_fail: OnFailAction | None = None, **config
    ) -> Guard:
        """链式添加 validator（传类自动实例化）；on_fail 未指定时用 validator 默认动作。"""
        if isinstance(validator, type):
            validator = validator()
        self._validators.append((validator, on_fail, config))
        return self

    async def validate(self, text: str) -> ValidationResult:
        """依次执行 validator，任一失败即返回（短路）。"""
        for validator, on_fail, config in self._validators:
            result = await validator.validate(text, **config)
            if not result.passed:
                if on_fail is not None:
                    result = ValidationResult(
                        passed=False,
                        reason=result.reason,
                        fixed=result.fixed,
                        on_fail=on_fail,
                    )
                return result
        return ValidationResult(passed=True)
