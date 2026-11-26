"""文本判定的语言适配工具（中日韩 vs 西文）。

为什么需要它：
    ragas / deepeval 的实现普遍假设「有空格分词」：
    `len(span.split())`、`(?<=[.!?])\\s+`、sacrebleu 默认 13a、ROUGE 默认按空白切词。
    这些在中文上会**静默失效**（整句变成 1 个 token、句子永远拆不开），
    分数看着正常、其实什么都没测到。

已登记的同类修复（都是 sec 增补、英文行为不变）：
    - `QuotedSpansAlignment`：CJK 按字符数算片段长度 + NFKC + 去空格
    - `ContextRecall`（Jev 路径）：拆句补 `。！？；`
    - `BleuScore` / `RougeScore`：CJK 换分词（这个模块）
"""

from __future__ import annotations

import re

__all__ = ["CJK_RE", "has_cjk"]

#: 平假名 / 片假名 / 扩展 CJK / CJK 统一汉字 / 谚文
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")


def has_cjk(text: str) -> bool:
    """文本里是否含中日韩字符（决定要不要换分词/拆句策略）。"""
    return bool(CJK_RE.search(text or ""))
