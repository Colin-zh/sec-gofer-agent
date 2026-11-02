"""JSON 校验 validator：text 必须是可解析的 JSON。"""

from __future__ import annotations

import json

from sec.guardrails.validator import ValidationResult, Validator


class ValidJSON(Validator):
    """检查 text 是否是合法 JSON。

    Examples:
        # 正常（合法 JSON）
        await ValidJSON().validate('{"a": 1}')
        # 失败（非法 JSON）
        await ValidJSON().validate("not json")
        # 边界（空串 JSONDecodeError）
        await ValidJSON().validate("")
    """

    use_cases = ("structured_data", "codegen")
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("object",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            return self._fail(reason=f"不是合法 JSON：{exc}")
        return self._pass()
