"""SQL 语法校验 validator：text 必须能解析出有效 SQL statement。"""

from __future__ import annotations

import sqlparse

from sec.guardrails.validator import ValidationResult, Validator


class ValidSQL(Validator):
    """检查 text 是否能解析出有效的 SQL statement（基于 sqlparse）。

    Examples:
        # 正常（有效 SQL）
        await ValidSQL().validate("SELECT * FROM users")
        # 失败（空串无 statement）
        await ValidSQL().validate("")
        # 边界（纯空白无有效 statement，失败）
        await ValidSQL().validate("   ")
    """

    use_cases = ("text2sql", "codegen")
    risk_categories = ("invalid_code",)
    infra = ("rules",)
    content_types = ("sql",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        statements = sqlparse.parse(text)
        if not statements or all(not str(s).strip() for s in statements):
            return self._fail(reason="不是有效 SQL")
        return self._pass()
