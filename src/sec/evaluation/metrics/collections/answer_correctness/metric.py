"""AnswerCorrectness：事实正确性(F-beta) 与语义相似度的加权组合（ragas 原版管线）。

| 步骤 | 提示词 | 调用 |
| --- | --- | --- |
| ① 拆 response / reference 的原子陈述 | `prompts/statement_generator.md`（ragas 原文） | 2 |
| ② TP/FP/FN 分类 | `prompts/correctness_classifier.md`（ragas 原文） | 1 |
| ③ 语义相似度 | embedding 余弦（`weights[1] > 0` 时必须给 `embedder`） | 0 |
| ④ 加权 | `weights=(0.75, 0.25)`，`beta` 可调 | — |

三个提示词都与 ragas `answer_correctness/util.py` **逐句对应（仅英译中）**。
ragas 用 instructor 强制结构化，正文里没写 JSON 形状；我们用 `output=` 追加 schema 块，
正文保持原文。

比 ragas 多的一道校验：分类结果里的每条陈述必须**真的来自**我们给的两组陈述
（`answer` / `ground_truth`）。ragas 不校验——模型可以编造一条不存在的陈述塞进 TP，
把 F1 灌高。这里直接报 `error`，不静默接受。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask, cosine
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.prompt import PromptDoc, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.llm.embedding import Embedder

__all__ = ["AnswerCorrectness"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


@dataclass
class _StatementIn:
    question: str
    answer: str


@dataclass
class _Statements:
    statements: list[str]


@dataclass
class _StatementWithReason:
    statement: str
    reason: str = ""


@dataclass
class _Classification:
    TP: list[_StatementWithReason] = field(default_factory=list)
    FP: list[_StatementWithReason] = field(default_factory=list)
    FN: list[_StatementWithReason] = field(default_factory=list)


@dataclass
class _ClassifierIn:
    question: str
    answer: list[str]
    ground_truth: list[str]


class AnswerCorrectness(Metric):
    """答案正确性：`response` 与参考答案 `reference` **差多少**（**需要金标**）。

    与 `AnswerAccuracy` 的分工：`Accuracy` 问「对得上吗」（三档），`Correctness` 问
    「差在哪、差多少」（连续分，可回归比较）。两个分量加权：**事实 F-beta** + **语义余弦**。
    调用次数固定 **3 次**，与陈述条数无关。

    解决什么问题：**和标准答案差多少**——需要「可回归比较的连续分」时用它。
    比 `AnswerAccuracy` 细（能指出差在哪），比 `FactualCorrectness` 全（多了语义分量）：
    事实对了但措辞差很多、或措辞像但事实错，都能拉开差距。

    Steps:

    1. 拆 `response` 的原子陈述（1 次调用）
    2. 拆 `reference` 的原子陈述（1 次调用）
    3. 两组陈述交给分类器，一次分到 `TP` / `FP` / `FN`（1 次调用）
    4. 用 TP/FP/FN 算事实 F-beta（`beta` 默认 1 → F1）
    5. 算 `cosine(embed(response), embed(reference))` 作语义分量
    6. `score = (事实 × w0 + 语义 × w1) / (w0 + w1)`，默认 `(0.75, 0.25)`

    Usage:

    ```python
    from sec.config import current_settings
    from sec.evaluation import LLMTestCase
    from sec.evaluation.metrics import AnswerCorrectness
    from sec.llm.embedding import OpenAICompatibleEmbedder
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    embedder = OpenAICompatibleEmbedder.from_settings(current_settings())
    case = LLMTestCase(
        user_input="法国的首都是哪里？",
        response="巴黎是法国的首都，市区人口约 210 万。",
        reference="法国的首都是巴黎。",
    )

    metric = AnswerCorrectness(llm_provider=provider, embedder=embedder)   # 3 次调用
    result = await metric.ascore(case.user_input, case.response, case.reference)
    print(result.value, result.status)                       # 约 0.73 scored
    print(result.traces["factuality"], result.traces["similarity"])
    print(result.traces["fp"])          # 被判成「参考里没有」的陈述

    # 只要事实、不要语义：不需要 embedder
    factual_only = AnswerCorrectness(llm_provider=provider, weights=(1.0, 0.0))
    ```

    Attributes:

    - `statement_prompt`：拆陈述的提示词（ragas 原文）
    - `classifier_prompt`：TP/FP/FN 分类的提示词（ragas 原文）
    - `weights`：`(事实权重, 语义权重)`；`w1 > 0` 时必须有 `embedder`
    - `beta`：F-beta 的 `β`；`β > 1` 偏召回，`β < 1` 偏精确
    - `embedder`：相似度用的向量模型（`weights=(1.0, 0.0)` 时可为 `None`）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺必备列（或全空白） | `skipped`（不调用模型） |
    | 任一方拆不出陈述 | `skipped`（ragas 这时给 `factuality=1.0`，等于白送满分） |
    | 分类里出现输入中没有的陈述 | `error`（ragas 不校验，模型可编造陈述灌高 F1） |
    | 输出不是合法 JSON | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        settings: Settings | None = None,
        embedder: Embedder | None = None,
        weights: tuple[float, float] = (0.75, 0.25),
        beta: float = 1.0,
        name: str = "answer_correctness",
        threshold: float | None = None,
    ) -> None:
        """初始化答案正确性指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `settings`：显式配置；`None` → `current_settings()`
        - `embedder`：向量模型，用于语义分量。`weights[1] > 0` 时必填，
          否则构造期 `ValueError`
        - `weights`：`(事实权重, 语义权重)`，必须两个非负、至少一个非零。
          `(1.0, 0.0)` = 只要事实；`(0.0, 1.0)` = 只要语义
        - `beta`：F-beta 的 `β`，默认 `1.0`（F1）。`> 1` 更看重召回（FN 扣分更重）
        - `name`：报告里的指标名，默认 `"answer_correctness"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`weights` 形状/取值非法、`beta <= 0`，或语义权重大于 0
          却没给 `embedder`
        """
        from sec.llm.providers import resolve_provider

        if len(weights) != 2 or all(w == 0 for w in weights) or any(w < 0 for w in weights):
            raise ValueError("weights 必须是两个非负权重，且至少一个非零")
        if weights[1] > 0 and embedder is None:
            raise ValueError("similarity 权重 > 0 时必须提供 embedder")
        if beta <= 0:
            raise ValueError("beta 必须 > 0")
        self.llm_provider = llm_provider or resolve_provider(settings)
        self.embedder = embedder
        self.weights = weights
        self.beta = beta
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.statement_prompt = PromptDoc.load("statement_generator", base=_PROMPTS)
        self.classifier_prompt = PromptDoc.load("correctness_classifier", base=_PROMPTS)

    async def ascore(self, user_input: str, response: str, reference: str) -> MetricResult:
        missing = [
            label
            for label, value in (
                ("user_input", user_input),
                ("response", response),
                ("reference", reference),
            )
            if not value or not value.strip()
        ]
        if missing:
            return self._result(0.0, reason=f"缺 {missing}", status="skipped")

        resp_stmts = await self._statements(user_input, response)
        ref_stmts = await self._statements(user_input, reference)
        if not resp_stmts or not ref_stmts:
            # 拆不出陈述就没法比对事实（ragas 这时给 factuality=1.0，等于白送满分）
            return self._result(
                0.0, reason="response/reference 里没有可比对的陈述", status="skipped"
            )

        classified = await self._classify(user_input, resp_stmts, ref_stmts)
        factuality = self._fbeta(len(classified.TP), len(classified.FP), len(classified.FN))
        similarity = await self._similarity(response, reference) if self.weights[1] > 0 else 0.0
        score = (factuality * self.weights[0] + similarity * self.weights[1]) / sum(self.weights)
        return self._result(
            min(1.0, max(0.0, score)),
            reason=f"事实 F{self.beta:g}={factuality:.2f} · 语义={similarity:.2f}",
            factuality=factuality,
            similarity=similarity,
            tp=[item.statement for item in classified.TP],
            fp=[item.statement for item in classified.FP],
            fn=[item.statement for item in classified.FN],
            classifications={
                key: [{"statement": item.statement, "reason": item.reason} for item in items]
                for key, items in (
                    ("TP", classified.TP),
                    ("FP", classified.FP),
                    ("FN", classified.FN),
                )
            },
        )

    async def _statements(self, question: str, text: str) -> list[str]:
        raw = await ask(
            self.llm_provider,
            self.statement_prompt.render(
                input_data=_StatementIn(question=question, answer=text), output=_Statements
            ),
        )
        data = parse_json(raw)
        if data is None:
            # 解析失败 ≠ 空：冒泡给外层记 status="error"
            raise ValueError(f"陈述拆解输出不是合法 JSON：{str(raw)[:60]!r}")
        return [
            item.strip()
            for item in from_dict(_Statements, data).statements
            if item and item.strip()
        ]

    async def _classify(
        self, question: str, answer: list[str], ground_truth: list[str]
    ) -> _Classification:
        raw = await ask(
            self.llm_provider,
            self.classifier_prompt.render(
                input_data=_ClassifierIn(
                    question=question, answer=answer, ground_truth=ground_truth
                ),
                output=_Classification,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"TP/FP/FN 分类输出不是合法 JSON：{str(raw)[:60]!r}")
        classified = from_dict(_Classification, data)
        self._validate_membership(classified, answer, ground_truth)
        return classified

    @staticmethod
    def _validate_membership(
        classified: _Classification, answer: list[str], ground_truth: list[str]
    ) -> None:
        """分类结果必须来自我们给的陈述——否则模型能编造陈述抬高 F1。"""
        allowed = {item.strip() for item in [*answer, *ground_truth]}
        foreign = [
            item.statement
            for items in (classified.TP, classified.FP, classified.FN)
            for item in items
            if item.statement.strip() not in allowed
        ]
        if foreign:
            raise ValueError(f"分类结果里出现了输入中没有的陈述：{foreign[:3]}")

    def _fbeta(self, tp: int, fp: int, fn: int) -> float:
        # ragas 的边界处理：分母为 0 时看**对面**有没有东西。
        #   TP+FP=0 且 FN>0 → precision 0（答案一条都没对上参考）
        #   TP+FN=0 且 FP>0 → recall 0
        precision = (1.0 if fn == 0 else 0.0) if tp + fp == 0 else tp / (tp + fp)
        recall = (1.0 if fp == 0 else 0.0) if tp + fn == 0 else tp / (tp + fn)
        if precision + recall == 0:
            return 0.0
        b2 = self.beta**2
        return (1 + b2) * precision * recall / (b2 * precision + recall)

    async def _similarity(self, response: str, reference: str) -> float:
        assert self.embedder is not None
        vectors = await self.embedder.embed([response, reference])
        return max(0.0, min(1.0, cosine(vectors[0], vectors[1])))
