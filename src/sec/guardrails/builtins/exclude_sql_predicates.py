"""排除 SQL 谓词 validator：防止 SQL 注入（DROP/DELETE/UPDATE 等危险谓词）。"""

from __future__ import annotations

import re

from sec.guardrails.validator import ValidationResult, Validator

_DEFAULT_FORBIDDEN = re.compile(
    r"\b(DROP|DELETE|UPDATE|INSERT|TRUNCATE|ALTER|GRANT|REVOKE)\b", re.IGNORECASE
)


class ExcludeSQLPredicates(Validator):
    """检查 text 是否含禁止的 SQL 谓词（默认 DROP/DELETE/UPDATE 等，防注入）。

    Examples:
        # 正常（无禁止谓词）
        await ExcludeSQLPredicates().validate("SELECT * FROM users")
        # 失败（含 DROP）
        await ExcludeSQLPredicates().validate("DROP TABLE users")
        # 边界（dropped 不是完整 DROP 词，通过）
        await ExcludeSQLPredicates().validate("dropped")
    """

    use_cases = ("text2sql", "codegen")
    risk_categories = ("code_exploits",)
    infra = ("rules",)
    content_types = ("sql",)
    on_fail = "reject"

    async def validate(
        self, text: str, *, predicates: re.Pattern | None = None, **config
    ) -> ValidationResult:
        forbidden = predicates or _DEFAULT_FORBIDDEN
        match = forbidden.search(text)
        if match is None:
            return self._pass()
        return self._fail(reason=f"含禁止的 SQL 谓词：{match.group(1).upper()}")
