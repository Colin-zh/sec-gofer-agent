"""文本切分工具：段落 + 句子级切分（knowledge / episodic 复用）。"""

from __future__ import annotations

_SENTENCE_ENDS = "。．.！!？?；;…"


def split_text(text: str, chunk_size: int) -> list[str]:
    """段落 + 句子级切分。

    按 ``\\n\\n`` 切段落，段落内按句尾符号（。．. ！! ？? ；; …）切句子，
    句子聚合到 chunk_size（不碎片化，也不切断句子）；超长单句（无句号的代码/日志）
    按字符硬切兑底。
    """
    if not text:
        return []
    chunks: list[str] = []
    for paragraph in text.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        current = ""
        for sentence in _split_sentences(paragraph):
            if len(sentence) > chunk_size:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.extend(
                    sentence[i : i + chunk_size] for i in range(0, len(sentence), chunk_size)
                )
                continue
            if current and len(current) + len(sentence) > chunk_size:
                chunks.append(current)
                current = sentence
            else:
                current += sentence
        if current:
            chunks.append(current)
    return chunks


def _split_sentences(paragraph: str) -> list[str]:
    """按句尾符号切句子（保留句尾符号）。"""
    sentences: list[str] = []
    start = 0
    for i, ch in enumerate(paragraph):
        if ch in _SENTENCE_ENDS:
            sentences.append(paragraph[start : i + 1])
            start = i + 1
    if start < len(paragraph):
        sentences.append(paragraph[start:])
    return sentences
