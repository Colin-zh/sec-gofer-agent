"""RougeScore：n-gram / LCS 重合度（rouge_score，非 LLM；对齐 ragas 同名指标）。

解决什么问题：
    「摘要/长答案覆盖了多少原文要点」。`rouge1` 看 unigram 重合，`rougeL` 看最长公共子序列，
    三种 mode 分别取 F / 精确率 / 召回率。

Steps:
    1. `rouge_scorer.RougeScorer([rouge_type], use_stemmer=True)`
    2. `scorer.score(reference, response)` → 取 `mode` 那个字段
    3. 中文自动换字级分词器（见下）

Usage:
    ```python
    metric = RougeScore(rouge_type="rougeL", mode="fmeasure")
    await metric.ascore(reference="退款 3 个工作日到账", response="退款 3 个工作日到账")  # 1.0
    ```

Attributes:
    rouge_type (`str`): `"rouge1"` 或 `"rougeL"`（与上游一致，没有 rouge2）。
    mode (`str`): `"fmeasure"` / `"precision"` / `"recall"`。
    name (`str`): 报告中的指标名，默认 `"rouge_score"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - 空输入 → `skipped`
    - 缺 `rouge-score` → `ImportError`
    - **中文兼容（sec 增补）**：文本含中日韩字符时换成**字级分词**
      （每个 CJK 字符算一个 token，连续的字母数字算一个 token）。
      `rouge_scorer` 默认 `text.split()`，中文整句是 1 个 token → `rougeL` 只剩 0/1 两个取值，
      分数没信息量。英文行为与上游一致（仍用 `use_stemmer=True`）。
"""

from __future__ import annotations

import re
import typing as t

from sec.evaluation.metrics._text import has_cjk
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult

__all__ = ["RougeScore"]

#: 字级切分：CJK 单字各自成 token；连续的字母/数字/下划线算一个 token；其余（空格标点）丢弃。
_TOKEN_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]|[A-Za-z0-9_]+")


class _CjkTokenizer:
    """rouge_score 的 tokenizer 协议：只需一个 `tokenize()` 方法。

    `rouge_scorer` 默认用 `DefaultTokenizer`（`text.split()` + 可选 Porter 词干），
    中文整句会变成一个 token；这里改成**字级**切分。
    """

    def tokenize(self, text: str) -> list[str]:
        return _TOKEN_RE.findall(text)


class RougeScore(Metric):
    """ROUGE：rouge1 / rougeL 重合度（中文自动字级分词）。

    解决什么问题：
        摘要类答案「覆盖了原文多少要点」的字面判据。

    Steps:
        1. 选 `rouge_type` 与 `mode`
        2. `rouge_scorer` 打分（中文用字级 tokenizer）
        3. 取对应字段

    Usage:
        ```python
        metric = RougeScore()
        result = await metric.ascore(reference="退款 3 个工作日到账", response="3 个工作日退款到账")
        ```

    Attributes:
        rouge_type: `"rouge1"` / `"rougeL"`。
        mode: `"fmeasure"` / `"precision"` / `"recall"`。
        name: 指标名（默认 `"rouge_score"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        空输入 `skipped`；中文换字级分词（sec 增补）；英文与上游一致。
    """

    def __init__(
        self,
        rouge_type: t.Literal["rouge1", "rougeL"] = "rougeL",
        mode: t.Literal["fmeasure", "precision", "recall"] = "fmeasure",
        name: str = "rouge_score",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            rouge_type (`str`):
                `"rouge1"`（unigram 重合）或 `"rougeL"`（最长公共子序列），默认 `"rougeL"`。
            mode (`str`):
                `"fmeasure"` / `"precision"` / `"recall"`，默认 `"fmeasure"`。
            name (`str`):
                指标名，默认 `"rouge_score"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。

        Raises:
            ValueError: `rouge_type` 或 `mode` 不在允许取值内。
        """
        if rouge_type not in ("rouge1", "rougeL"):
            raise ValueError('rouge_type 只能是 "rouge1" 或 "rougeL"')
        if mode not in ("fmeasure", "precision", "recall"):
            raise ValueError('mode 只能是 "fmeasure" / "precision" / "recall"')
        self.name = name
        self.rouge_type = rouge_type
        self.mode = mode
        self._init_threshold(threshold, 0.5)

    async def ascore(self, reference: str, response: str) -> MetricResult:
        try:
            from rouge_score import rouge_scorer  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ImportError(
                "rouge_score is required for RougeScore. "
                "Install it with `uv pip install rouge-score`（或 `sec[eval]` extra）"
            ) from exc

        if not reference.strip() or not response.strip():
            return self._result(0.0, reason="reference 或 response 为空", status="skipped")
        cjk = has_cjk(f"{reference}{response}")
        if cjk:
            # 中文没有空格：默认 text.split() 会让「整句」= 1 token，rougeL 只剩 0/1
            scorer = rouge_scorer.RougeScorer(
                [self.rouge_type], use_stemmer=False, tokenizer=_CjkTokenizer()
            )
        else:
            scorer = rouge_scorer.RougeScorer([self.rouge_type], use_stemmer=True)
        scores = scorer.score(reference, response)
        score = getattr(scores[self.rouge_type], self.mode)
        return self._result(float(score), cjk_tokenized=cjk)
