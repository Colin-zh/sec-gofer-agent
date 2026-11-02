"""阅读时间校验 validator：text 的预计阅读时间不得超上限。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator


class ReadingTime(Validator):
    """检查 text 的预计阅读时间（按 words_per_minute）是否超 max_minutes。

    Examples:
        # 正常（阅读时间在限内）
        await ReadingTime().validate("hello world", max_minutes=1)
        # 失败（阅读时间超限）
        await ReadingTime().validate("a " * 400, max_minutes=1, words_per_minute=200)
        # 边界（空串 0 词，通过）
        await ReadingTime().validate("", max_minutes=1)
    """

    use_cases = ("summarization", "rag")
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(
        self,
        text: str,
        *,
        max_minutes: float,
        words_per_minute: int = 200,
        **config,
    ) -> ValidationResult:
        words = len(text.split())
        minutes = words / words_per_minute
        if minutes > max_minutes:
            return self._fail(reason=f"阅读时间 {minutes:.1f} 分钟超上限 {max_minutes}")
        return self._pass()
