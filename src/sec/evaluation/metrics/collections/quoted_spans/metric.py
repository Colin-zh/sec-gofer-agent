"""QuotedSpansAlignment：回答里引号内的原话是否逐字出现在检索上下文里（**零模型**）。

对齐 ragas 同名指标：同一个正则（`" " ' ' 「」 ` ´` 包裹的内容）、同一套归一化
（连续空白压成一个 + strip + 小写），`min_span_words` 与 `casefold` 两个参数同名同默认值。

```text
1. 抽引号片段：len(span.split()) >= min_span_words（默认 3）
2. 归一化：空白压平 + 小写
3. 命中：片段是否是「所有上下文拼起来」的子串
4. score = matched / total
```

它**只管字面**：片段真的在原文里就算命中，哪怕被引到错误的结论下；
「引用标号 `[N]` 指错段落」归 `CitationFaithfulness`，「断言有没有依据」归 `Faithfulness`。

**相对上游的两处改动**：

1. 没有引用片段时记 `skipped`（ragas 返回 1.0——「没引用 = 没有不一致」，我们不拿 1 分冒充通过）
2. **中文兼容**（上游对中文基本不可用）：
   - 引号字符集补 `「」『』`（上游没有，中文最常见的引号会被整段漏掉）
   - 长度门槛：西文按空格分词 ≥ `min_span_words`；中日韩按**字符数** ≥ `min_span_chars`（默认 6）
   - 归一化额外做 NFKC（全角→半角）与**中日韩去空格**
     （「退款将在 3 个工作日内」与「退款将在3个工作日内」必须视为同一句）

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
"""

from __future__ import annotations

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.quoted_spans.util import (
    count_matched_spans,
    extract_quoted_spans,
    normalize_text,
)
from sec.evaluation.metrics.result import MetricResult

__all__ = ["QuotedSpansAlignment"]


class QuotedSpansAlignment(Metric):
    """引用字面对齐：引号内的片段是否**逐字**出现在检索上下文里。

    解决什么问题：**伪造引用**——模型给一段话加引号，显得像摘自原文，其实原文没有。
    纯字符串比对，零 LLM 调用、零抖动，可进 CI 做确定性回归。

    与同组指标的分工：

    | 指标 | 查什么 | 能抓「标错段落」吗 |
    | --- | --- | --- |
    | `QuotedSpansAlignment` | 引号里的文本是否在原文（字面） | ❌ |
    | `Faithfulness` | 断言在上下文**某处**有没有依据 | ❌ |
    | `CitationFaithfulness` | `[N]` 标号是否指向正确段落 | ✅ |

    Steps:

    1. 用正则抽出引号片段（西文 ≥ `min_span_words` 词；中文 ≥ `min_span_chars` 字）
    2. 归一化：NFKC（全角→半角）+ 空白压平 + 小写；中日韩额外去掉空格（`casefold=False` 可关）
    3. 逐个判断是否为「所有上下文拼起来」的子串
    4. `score = 命中数 / 引用片段数`

    调用次数 = **0**（不碰模型）。

    Usage:

    ```python
    from sec.evaluation.metrics import QuotedSpansAlignment

    metric = QuotedSpansAlignment()      # 0 次调用
    result = await metric.ascore(
        response='政策写着 "7 days no reason return"，但没提 "30 days free return"。',
        retrieved_contexts=("Policy: 7 days no reason return for most items.",),
    )
    print(result.value, result.status)   # 0.5（1 条命中、1 条找不到），scored
    ```

    Attributes:

    - `casefold`：匹配前是否归一化（NFKC + 压平空白 + 小写 + 中日韩去空格），默认 `True`
    - `min_span_words`：西文片段最少几个词（按空格切分），默认 3
    - `min_span_chars`：中文片段最少几个字（sec 增补），默认 6
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | `response` 里没有任何（够长的）引用片段 | `skipped`（ragas 给 1.0，我们不冒充通过） |
    | 片段全命中 / 全未命中 | `1.0` / `0.0`，状态 `scored` |
    | 中文引文 | 按**字符数**判长度（≥ `min_span_chars`），空格差异不影响匹配 |
    """

    def __init__(
        self,
        casefold: bool = True,
        min_span_words: int = 3,
        min_span_chars: int = 6,
        name: str = "quoted_spans_alignment",
        threshold: float | None = None,
    ) -> None:
        """初始化引用字面对齐指标。

        Parameters:

        - `casefold`：匹配前是否归一化空白并转小写，默认 `True`（上游同名参数）
        - `min_span_words`：西文引用片段最少几个空格分词，默认 3（上游同名参数）
        - `min_span_chars`：中文引用片段最少几个字，默认 6（sec 增补；中文按空格分词恒为 1，
          沿用上游门槛会把中文引用全过滤掉）
        - `name`：报告里的指标名，默认 `"quoted_spans_alignment"`
        - `threshold`：通过阈值，默认 `0.5`
        """
        self.name = name
        self.casefold = casefold
        self.min_span_words = min_span_words
        self.min_span_chars = min_span_chars
        self._init_threshold(threshold, 0.5)

    async def ascore(self, response: str, retrieved_contexts: tuple[str, ...]) -> MetricResult:
        retrieved_contexts = self._texts(retrieved_contexts)
        spans = extract_quoted_spans(
            response, min_len=self.min_span_words, min_chars=self.min_span_chars
        )
        if not spans:
            return self._result(
                0.0,
                reason="response 里没有引用片段，无从核对",
                status="skipped",
            )
        matched, total = count_matched_spans(
            spans, list(retrieved_contexts), casefold=self.casefold
        )
        score = matched / total if total > 0 else 0.0
        joined = normalize_text(" ".join(retrieved_contexts))
        missing = tuple(span for span in spans if span and normalize_text(span) not in joined)
        return self._result(
            score,
            reason=(
                f"{matched}/{total} 个引用片段能在原文找到"
                if matched == total
                else f"{total - matched}/{total} 个引用片段在原文找不到：" + "；".join(missing[:3])
            ),
            matched=matched,
            total=total,
        )
