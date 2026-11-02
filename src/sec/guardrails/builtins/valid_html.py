"""HTML 校验 validator：text 必须是标签闭合的 HTML。"""

from __future__ import annotations

from html.parser import HTMLParser

from sec.guardrails.validator import ValidationResult, Validator

_VOID_TAGS = {
    "br",
    "img",
    "hr",
    "meta",
    "link",
    "input",
    "area",
    "base",
    "col",
    "embed",
    "source",
    "track",
    "wbr",
}


class _StackParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.unclosed: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag.lower() not in _VOID_TAGS:
            self.unclosed.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.unclosed:
            self.unclosed.remove(tag)


class ValidHTML(Validator):
    """检查 text 是否是标签闭合的合法 HTML。

    Examples:
        # 正常（标签闭合）
        await ValidHTML().validate("<p>hello</p>")
        # 失败（未闭合）
        await ValidHTML().validate("<p>unclosed")
        # 边界（空串无标签，通过）
        await ValidHTML().validate("")
    """

    use_cases = ("codegen",)
    risk_categories = ("invalid_code",)
    infra = ("rules",)
    content_types = ("code",)
    on_fail = "reject"

    async def validate(self, text: str, **config) -> ValidationResult:
        parser = _StackParser()
        parser.feed(text)
        if parser.unclosed:
            return self._fail(reason=f"未闭合标签：{parser.unclosed}")
        return self._pass()
