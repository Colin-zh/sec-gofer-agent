"""QuotedSpansAlignment 的纯字符串工具（抽引号片段 + 归一化子串匹配）。

与 ragas 同名实现的关系：

| 项 | ragas | sec |
| --- | --- | --- |
| 引号正则 | `" " ' ' ` ´` 等 | **相同** |
| 归一化 | 空白压平 + 小写 | 空白压平 + 小写 + **NFKC（全角→半角）** + **中日韩去空格** |
| 片段长度门槛 | 空格分词 ≥ `min_span_words` | 西文同上游；中日韩按**字符数** ≥ `min_span_chars` |

为什么中文要单独处理：`len(span.split())` 对中文永远等于 1（中文不靠空格分词），
`min_span_words=3` 会把所有中文引用都过滤掉——指标恒为 `skipped`。
同理，中文原文里常有「3 个工作日」这种混排空格，逐字比较会假失败，所以中日韩一律去掉空格再比。
"""

from __future__ import annotations

import re
import unicodedata

#: 支持的开引号集合（闭引号用同一个集合——不区分方向，所以 `“…”`、`「…」`、`”…”` 都能配）。
#:
#: | 类别 | 字符 |
#: | --- | --- |
#: | 西文直引号 | `"` U+0022、`'` U+0027、`` ` `` U+0060、`´` U+00B4 |
#: | 西文弯引号 | `“` U+201C、`”` U+201D、`‘` U+2018、`’` U+2019 |
#: | 欧洲低位/高位 | `„` U+201E、`‟` U+201F |
#: | 中日韩角引号 | `「` U+300C、`」` U+300D、`『` U+300E、`』` U+300F |
#: | 全角直引号 | `＂` U+FF02、`＇` U+FF07（NFKC 后会变成 `"` / `'`） |
#:
#: 不支持（并非引号或另有含义）：`《》`、`〈〉`（书名号/尖括号）、`﹁﹂﹃﹄`（竖排变体）。
_QUOTE_CHARS = (
    r'"\u201c\u201d\u201e\u201f\'\u2018\u2019`\u00b4'
    r"\u300c\u300d\u300e\u300f\uff02\uff07"
)
_QUOTE_RE = re.compile(f"[{_QUOTE_CHARS}](.*?)[{_QUOTE_CHARS}]")

#: 词内撇号（`It's` / `don't`）不是引号：先换成占位符，避免跟真正的引号配对错位。
#: 上游没处理这件事——`He said "It's fine"` 之外的英文单引号几乎必错。
_APOSTROPHE_RE = re.compile(r"(?<=[A-Za-z0-9])['\u2019\uff07](?=[A-Za-z0-9])")
_PLACEHOLDER = "\u0001"

#: 中日韩（含假名、谚文）——这类文本不靠空格分词。
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")

__all__ = ["count_matched_spans", "extract_quoted_spans", "normalize_text", "span_size"]


def normalize_text(text: str) -> str:
    """归一化：NFKC（全角→半角）→ 空白压平 → 小写；中日韩再去掉空格。"""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = re.sub(r"\s+", " ", normalized).strip().lower()
    if _CJK_RE.search(normalized):
        # 中文/日文里空格不承载语义：「退款将在 3 个工作日内」与「退款将在3个工作日内」是同一句
        normalized = normalized.replace(" ", "")
    return normalized


def span_size(span: str) -> tuple[int, str]:
    """片段长度与计量单位：西文按空格分词（`words`），中日韩按字符数（`chars`）。"""
    if _CJK_RE.search(span):
        return len(re.sub(r"\s+", "", span)), "chars"
    return len(span.split()), "words"


def extract_quoted_spans(answer: str, min_len: int = 3, min_chars: int = 6) -> list[str]:
    """抽出引号片段；西文要求 ≥ `min_len` 个词，中日韩要求 ≥ `min_chars` 个字。"""
    # 词内撇号先遮住，抽完再还原（否则 `It's 'xxx'` 会从撇号开始配对）
    shielded = _APOSTROPHE_RE.sub(_PLACEHOLDER, answer)
    spans: list[str] = []
    for match in _QUOTE_RE.finditer(shielded):
        span = (match.group(1) or "").replace(_PLACEHOLDER, "'").strip()
        if not span:
            continue
        size, unit = span_size(span)
        if size >= (min_chars if unit == "chars" else min_len):
            spans.append(span)
    return spans


def count_matched_spans(
    spans: list[str], sources: list[str], casefold: bool = True
) -> tuple[int, int]:
    """统计命中数：片段（归一化后）是否为「所有来源拼起来」的子串。"""
    if not spans:
        return 0, 0
    joined = " ".join(sources)
    normalized_sources = normalize_text(joined) if casefold else joined
    matched = 0
    for span in spans:
        normalized = normalize_text(span) if casefold else span
        if normalized and normalized in normalized_sources:
            matched += 1
    return matched, len(spans)
