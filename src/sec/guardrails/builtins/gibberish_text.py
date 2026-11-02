"""乱码检测 validator：text 不得是乱码（元音比例过低启发式）。"""

from __future__ import annotations

from sec.guardrails.validator import ValidationResult, Validator

_VOWELS = set("aeiou")


def _is_gibberish(text: str) -> bool:
    letters = [c.lower() for c in text if c.isalpha()]
    if not letters:
        return False  # 无字母不判乱码
    vowels = sum(1 for c in letters if c in _VOWELS)
    return vowels / len(letters) < 0.2


class GibberishText(Validator):
    """检查 text 是否乱码（元音比例 < 20% 启发式）。

    Examples:
        # 正常（有元音的正常文本）
        await GibberishText().validate("hello world")
        # 失败（无元音乱码）
        await GibberishText().validate("asdfghjkl")
        # 边界（无字母不判乱码，通过）
        await GibberishText().validate("12345")
    """

    use_cases = ("summarization", "rag")
    risk_categories = ("formatting",)
    infra = ("rules",)
    content_types = ("string",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        if _is_gibberish(text):
            return self._fail(reason="疑似乱码")
        return self._pass()
