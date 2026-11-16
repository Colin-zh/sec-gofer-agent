"""QuotedSpansAlignment：答案里的引用片段是否逐字来自检索上下文（非 LLM）。"""

from __future__ import annotations

import re

_QUOTE_RE = re.compile(
    r'["\u201c\u201d\u201e\u201f\'\u2018\u2019`\u00b4](.*?)["\u201c\u201d\u201e\u201f\'\u2018\u2019`\u00b4]'
)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def extract_quoted_spans(answer: str, min_len: int = 3) -> list[str]:
    spans: list[str] = []
    for match in _QUOTE_RE.finditer(answer):
        span = (match.group(1) or "").strip()
        if len(span.split()) >= min_len:
            spans.append(span)
    return spans


def count_matched_spans(
    spans: list[str], sources: list[str], casefold: bool = True
) -> tuple[int, int]:
    if not spans:
        return 0, 0
    joined = " ".join(sources)
    normalized = _normalize(joined) if casefold else joined
    matched = 0
    for span in spans:
        norm = _normalize(span) if casefold else span
        if norm and norm in normalized:
            matched += 1
    return matched, len(spans)


__all__ = ["count_matched_spans", "extract_quoted_spans"]
