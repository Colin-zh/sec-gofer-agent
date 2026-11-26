"""BleuScore：reference 与 response 的 n-gram 重合度（sacrebleu，非 LLM；对齐 ragas 同名指标）。

解决什么问题：
    「答案和参考文本的**字面**重合度」——机器翻译/短答案这类「措辞应当一致」的场景。
    它不判语义：换个说法就掉分（判语义用 `SemanticSimilarity`）。

Steps:
    1. 按 `". "` 分句（上游同款）
    2. `sacrebleu.corpus_bleu(hypotheses, references, **kwargs).score / 100`
    3. 中文自动换分词器（见下）

Usage:
    ```python
    metric = BleuScore()
    await metric.ascore(reference="The cat sat on the mat.", response="The cat sat on the mat.")
    # 中文自动 tokenize="zh"
    await metric.ascore(reference="退款 3 个工作日到账", response="退款 3 个工作日到账")
    ```

Attributes:
    name (`str`): 报告中的指标名，默认 `"bleu_score"`。
    kwargs (`dict`): 透传给 `corpus_bleu` 的参数（如 `{"smooth_method": "floor"}`）。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - 空 `reference` / 空 `response` → `skipped`（上游会算出一个无意义的 0）
    - 缺 `sacrebleu` → `ImportError`（不是静默 0）
    - **中文兼容（sec 增补）**：文本含中日韩字符且 `kwargs` 里没指定 `tokenize` 时，
      自动用 `tokenize="zh"`。理由同 `QuotedSpansAlignment`：sacrebleu 默认 13a 按空格切词，
      中文整句变 1 个 token，凑不出 4-gram → **连「完全一致」都算 0 分**（静默失效）。
      英文行为与上游完全一致；中文分数与 ragas 不可比（那是修 bug，不是同一口径）。
"""

from __future__ import annotations

import typing as t

from sec.evaluation.metrics._text import has_cjk
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult

__all__ = ["BleuScore"]


class BleuScore(Metric):
    """BLEU：n-gram 精确率（sacrebleu；中文自动用 zh 分词器）。

    解决什么问题：
        答案与参考文本「措辞该不该一致」的字面判据。

    Steps:
        1. 按 `". "` 分句
        2. `corpus_bleu(...).score / 100`
        3. 中文（含 CJK）自动 `tokenize="zh"`

    Usage:
        ```python
        metric = BleuScore()
        result = await metric.ascore(
            reference="退款 3 个工作日到账", response="退款 3 个工作日到账"
        )
        ```

    Attributes:
        name: 指标名（默认 `"bleu_score"`）。
        kwargs: 透传 `corpus_bleu` 的参数。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        空输入 `skipped`；中文自动换分词（sec 增补）；英文与上游一致。
    """

    def __init__(
        self,
        name: str = "bleu_score",
        kwargs: dict[str, t.Any] | None = None,
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            name (`str`):
                指标名，默认 `"bleu_score"`。
            kwargs (`dict | None`):
                透传给 `sacrebleu.corpus_bleu` 的参数；显式给 `tokenize` 时不再自动判断语言。
            threshold (`float | None`):
                通过阈值，默认 `0.5`（BLEU 很少满分，0.5 已是「措辞高度一致」）。
        """
        self.name = name
        self.kwargs = kwargs or {}
        self._init_threshold(threshold, 0.5)

    async def ascore(self, reference: str, response: str) -> MetricResult:
        try:
            from sacrebleu import corpus_bleu  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ImportError(
                "sacrebleu is required for BleuScore. "
                "Install it with `uv pip install sacrebleu`（或 `sec[eval]` extra）"
            ) from exc

        if not reference.strip() or not response.strip():
            return self._result(0.0, reason="reference 或 response 为空", status="skipped")
        reference_formatted = [[ref] for ref in reference.split(". ")]
        response_formatted = response.split(". ")
        kwargs = dict(self.kwargs)
        if "tokenize" not in kwargs and has_cjk(f"{reference}{response}"):
            # 中文没有空格：13a 分词下整句只有 1 个 token，4-gram 全 0（连完全一致也得 0）
            kwargs["tokenize"] = "zh"
        score = corpus_bleu(response_formatted, reference_formatted, **kwargs).score / 100
        return self._result(float(score))
