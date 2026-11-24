"""AnswerRelevancy：两条路线，回答同一个问题「这段输出切题吗」。

| 类 | 路线 | 判据单位 | 调用 |
| --- | --- | --- | --- |
| `AnswerRelevancy` | ragas：反推问题 → 与原问题比相似度 | 整段输出 | `strictness` 次（默认 3） |
| `AnswerRelevancyByStatement` | deepeval：拆陈述 → 逐条判是否在回答 | **单条陈述** | 2 次 |

两者都不需要 `reference`（只问切题，不问对错），也都**不看正确性**：
编造但切题的内容算相关。

与上游的差别（都有意，详见 `docs/notes/SecGoferAgent/evaluation/答案类指标.md`）：

- `AnswerRelevancy`：相似度取 **mean**（ragas 同款；旧实现取 max，偏乐观）；
  补上 ragas 的 **noncommittal 归零**（「不知道 / 看情况」这类回避式回答直接 0）；
  删除旧实现的 bigram 兜底（那测的是字面重合，会把「复述问题」判成高相关）。
- `AnswerRelevancyByStatement`：把 deepeval 的三值 `yes/no/borderline` 压成二值
  （三值在实际标注里无法稳定复现），严格度交给 `threshold`；不额外花一次调用生成 reason。
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask, clip, cosine
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.llm.providers import resolve_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.llm.embedding import Embedder

__all__ = ["AnswerRelevancy", "AnswerRelevancyByStatement"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


@dataclass
class _QuestionIn:
    response: str


def _as_flag(value: t.Any) -> int:
    """`noncommittal`：`0/1`、`"0"/"1"`、`True/False` 都收（pydantic 的宽松转换，显式化）。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        if value in {0, 1}:
            return value
        raise ValueError(f"noncommittal 只能是 0/1，收到 {value!r}")
    text = str(value).strip()
    if text in {"0", "1"}:
        return int(text)
    raise ValueError(f"noncommittal 必须是 0/1，收到 {value!r}")


@dataclass
class _QuestionOut:
    """对齐 ragas `AnswerRelevanceOutput`：两个字段都必填。"""

    question: str
    noncommittal: int


@dataclass
class _Statements:
    statements: list[str]


@dataclass
class _Reason:
    reason: str = ""


class AnswerRelevancy(Metric):
    """答案相关性：`response` 能不能**反推出**用户原本问的那件事。

    不需要金标，也**不看对错**：编造但切题的回答照样得高分。它只回答一个问题——
    「这段话是在聊这个吗」。

    `noncommittal` 指的是「回避式回答」：不知道 / 不确定 / 看情况 / 只重复问题不给实质内容。
    全部采样都回避时直接归零——但这些回避句仍能反推出像样的问题，相似度拦不住。

    解决什么问题：**这段回答是不是在答这个问题**——抓跑题、答非所问、以及「不知道 / 看情况」
    这类回避式敷衍。它**不看对错**：编造但切题的回答照样得高分。

    Steps:

    1. 把 `response` 交给模型，让它输出 `{question, noncommittal}`；重复 `strictness` 次
       → 拿到 `strictness` 个「这段话可能在回答的问题」+ 是否回避式
    2. 每个反推问题与 `user_input` 算余弦相似度
    3. `score = 相似度均值 × (0 if 全部 noncommittal else 1)`

    Usage:

    ```python
    from sec.config import current_settings
    from sec.evaluation import LLMTestCase
    from sec.evaluation.metrics import AnswerRelevancy
    from sec.llm.embedding import OpenAICompatibleEmbedder
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    embedder = OpenAICompatibleEmbedder.from_settings(current_settings())
    case = LLMTestCase(
        user_input="法国的首都是哪里？",
        response="巴黎是法国的首都，这座城市以建筑和文化闻名。",
    )

    metric = AnswerRelevancy(llm_provider=provider, embedder=embedder)   # strictness=3 → 3 次调用
    result = await metric.ascore(case.user_input, case.response)
    print(result.value, result.status)          # 0.9 上下 scored
    print(result.traces["questions"])           # 反推出的问题，可审计

    # 调试 prompt 时只跑一次反推
    once = AnswerRelevancy(llm_provider=provider, embedder=embedder, strictness=1)
    ```

    Attributes:

    - `question_prompt`：反推问题的提示词（ragas 原文）
    - `strictness`：**采样次数**（不是严格度）。`3` → 3 次调用 / 3 个反推问题，
      得分取余弦的**均值**；它只影响方差与成本，不影响阈值
    - `embedder`：余弦相似度用的向量模型（**构造期必填**，ragas 的 `embeddings` 同样必填）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺 `user_input` / `response`（或全空白） | `skipped`（不调用模型） |
    | 反推不出任何问题 | `error`（ragas 返回 `0.0`；这里不拿 0 冒充「没判出来」） |
    | `noncommittal` 不是 0/1 | `error` |
    | 全部采样都是回避式 | `scored`，`value=0` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        embedder: Embedder | None = None,
        settings: Settings | None = None,
        strictness: int = 3,
        name: str = "answer_relevancy",
        threshold: float | None = None,
    ) -> None:
        """初始化答案相关性指标（ragas 路线）。

        Parameters:

        - `llm_provider`：主模型，用于反推问题。`None` → 从 `settings` /
          `current_settings()` 现造
        - `embedder`：向量模型，**必填**（算相似度）。没给 → 构造期 `ValueError`
        - `settings`：显式配置；`None` → `current_settings()`
        - `strictness`：反推问题的**采样次数**，默认 `3`（与 ragas 一致）。
          调大 → 方差更小、成本更高，但「全部回避才归零」变得更难成立；
          调小（`1`）→ 最便宜，且最容易抓到回避式回答。必须 `>= 1`
        - `name`：报告里的指标名，默认 `"answer_relevancy"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`embedder` 为 `None`，或 `strictness < 1`
        """
        if strictness < 1:
            raise ValueError("strictness 必须 >= 1")
        if embedder is None:
            # ragas 的 `AnswerRelevancy(llm=..., embeddings=...)` 把 embeddings 也设为必填
            raise ValueError(
                "AnswerRelevancy 需要 embedder：得分是「反推问题与原问题的余弦相似度」"
            )
        self.llm_provider = llm_provider or resolve_provider(settings)
        self.embedder = embedder
        self.strictness = strictness
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.question_prompt = PromptDoc.load("question_reverse", base=_PROMPTS)

    async def ascore(self, user_input: str, response: str) -> MetricResult:
        if not user_input.strip() or not response.strip():
            return self._result(0.0, reason="缺 user_input/response", status="skipped")
        generated: list[str] = []
        flags: list[int] = []
        for _ in range(self.strictness):
            raw = await ask(
                self.llm_provider,
                self.question_prompt.render(
                    input_data=_QuestionIn(response=response), output=_QuestionOut
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"反推问题输出不是合法 JSON：{str(raw)[:60]!r}")
            question = str(data.get("question") or "")
            # ragas：`if result.question:` 才收，且原样加入（不做 strip）
            if question:
                generated.append(question)
                flags.append(_as_flag(data.get("noncommittal")))
        if not generated:
            return self._result(0.0, reason="无法从输出反推出问题（模型没给问题）", status="error")

        similarity = await self._similarity(user_input, generated)
        # ragas：score = 余弦均值 × (不是「全部回避」)。全部回避时结果就是 0。
        all_noncommittal = all(flags)
        score = similarity * int(not all_noncommittal)
        return self._result(
            score,
            reason=(
                f"{len(flags)} 次判定全是回避式回答（noncommittal）→ 0"
                if all_noncommittal
                else f"{len(generated)} 个反推问题的平均相似度 {similarity:.2f}"
            ),
            questions=generated,
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(
                category="off_topic",
                evidence=tuple(generated[:3]),
                suggestion="直接回答用户问的那件事",
            ),
        )

    async def _similarity(self, task: str, questions: list[str]) -> float:
        assert self.embedder is not None
        vectors = await self.embedder.embed([task, *questions])
        base = vectors[0]
        sims = [cosine(base, vector) for vector in vectors[1:]]
        # ragas 取平均（旧实现取 max，反推出一个像样的问题就能拿高分）
        return min(1.0, max(0.0, sum(sims) / len(sims)))


class AnswerRelevancyByStatement(Metric):
    """答案相关性：拆成陈述，逐条判「在不在回答用户问的事」。

    与 `AnswerRelevancy` 问同一个问题、走不同算法：那条看**整体意图**（反推一个问题比相似度），
    这条看**每一句**是否在答。两者会背离：一段回答只要整体切题，前者可能满分；
    而后者会把「顺带多说的那句话」抽出来单独看。

    三步（提示词与 deepeval `generate_statements.txt` / `generate_verdicts.txt` /
    `generate_reason.txt` 逐句对应，仅英译中）：

    1. 拆 `response` 为原子陈述（1 次调用）
    2. 一次生成**每陈述一个** verdict：`yes` / `no` / `borderline`（1 次调用）
    3. 给分数写一句人话（1 次调用；`include_reason=False` 可省）

    `score = 非 no 的条数 / 总条数`——`borderline` 算通过（deepeval 的
    `passing=(yes, borderline)`），所以它对「顺带多说一句」比对“严格二值”宽容。

    不需要金标、不需要 embedder，也**不看对错**（编造但切题算相关）。

    解决什么问题：**答案里的每一句都在回答问题吗**——定位到句子级别。
    一段回答整体切题、但夹带无关内容时，`AnswerRelevancy` 看不出来，这个指标能把
    那句无关的话单独拎出来（`traces["irrelevant"]`）。同样**不看对错**。

    Steps:

    1. 拆 `response` 为原子陈述（1 次调用）
    2. 一次生成**每陈述一个** verdict：`yes` / `no` / `borderline`（1 次调用）
    3. `score = 非 no 的条数 / 总条数`（`borderline` 算通过）
    4. 把所有 `no` 的理由汇总成一句 `reason`（1 次调用；`include_reason=False` 可省）

    Usage:

    ```python
    from sec.evaluation import LLMTestCase
    from sec.evaluation.metrics import AnswerRelevancyByStatement
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    case = LLMTestCase(
        user_input="法国的首都是哪里？",
        response="巴黎是法国的首都，这座城市以建筑和文化闻名。",
    )

    metric = AnswerRelevancyByStatement(llm_provider=provider)      # 3 次调用
    result = await metric.ascore(case.user_input, case.response)
    print(result.value, result.status)          # 0.5 ~ 1.0 scored
    print(result.traces["verdicts"])            # ['yes', 'borderline']
    print(result.traces["irrelevant"])          # 被判成 no 的陈述原文
    print(result.reason)                        # generate_reason 写的那句人话

    # 省一次调用：不要那句 reason
    cheap = AnswerRelevancyByStatement(llm_provider=provider, include_reason=False)
    ```

    Attributes:

    - `statements_prompt` / `verdicts_prompt` / `reason_prompt`：三个提示词
      （`include_reason=False` 时 `reason_prompt` 为 `None`）
    - `include_reason`：是否花第三次调用写 reason，默认 `True`（与 deepeval 一致）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺 `user_input` / `response`（或全空白） | `skipped`（不调用模型） |
    | 拆不出任何陈述（全空白 / 全是寒暄） | `skipped` |
    | verdict 数量 ≠ 陈述数量 | `error`（deepeval 原文要求「MUST equal」） |
    | verdict 不是 `yes` / `no` / `borderline` | `error`（不丢进「不相关」里凑数） |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        settings: Settings | None = None,
        include_reason: bool = True,
        name: str = "answer_relevancy_by_statement",
        threshold: float | None = None,
    ) -> None:
        """初始化答案相关性指标（deepeval 路线）。

        Parameters:

        - `llm_provider`：主模型。拆陈述、出 verdict、写 reason 都用它。
          `None` → 从 `settings` / `current_settings()` 现造。
          **不接受 Jev**：原版是「返回等长 verdict 列表」的自由生成，逐条 noul 表达不了
        - `settings`：显式配置；`None` → `current_settings()`
        - `include_reason`：是否额外花一次调用写 `reason`，默认 `True`（与 deepeval 一致）；
          `False` 时用程序侧的「x/y 条陈述相关」代替
        - `name`：报告里的指标名，默认 `"answer_relevancy_by_statement"`
        - `threshold`：通过阈值，默认 `0.5`
        """
        self.llm_provider = llm_provider or resolve_provider(settings)
        self.name = name
        self.include_reason = include_reason
        self._init_threshold(threshold, 0.5)
        self.statements_prompt = PromptDoc.load("statements", base=_PROMPTS)
        self.verdicts_prompt = PromptDoc.load("verdicts", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("reason", base=_PROMPTS) if include_reason else None

    async def ascore(self, user_input: str, response: str) -> MetricResult:
        if not user_input.strip() or not response.strip():
            return self._result(0.0, reason="缺 user_input/response", status="skipped")

        statements = await self._statements(response)
        if not statements:
            return self._result(
                0.0, reason="输出里没有可判的陈述（全空白或全是寒暄）", status="skipped"
            )

        verdicts = await self._verdicts(user_input, statements)
        pairs = list(zip(statements, verdicts, strict=True))
        # deepeval：passing = (yes, borderline)，只有 no 算不相关
        relevant = [text for text, (verdict, _) in pairs if verdict != "no"]
        irrelevant = [text for text, (verdict, _) in pairs if verdict == "no"]
        score = len(relevant) / len(statements)
        # deepeval：只把 verdict==no 的 reason 交给 reason 生成器
        irrelevant_reasons = [
            reason for _, (verdict, reason) in pairs if verdict == "no" and reason
        ]
        reason = await self._reason(user_input, score, irrelevant_reasons)
        return self._result(
            min(1.0, max(0.0, score)),
            reason=reason
            or f"{len(relevant)}/{len(statements)} 条陈述与问题相关"
            + (f"；不相关理由：{irrelevant_reasons[0]}" if irrelevant_reasons else ""),
            relevant_ratio=score,
            relevant=relevant,
            irrelevant=irrelevant,
            verdicts=[verdict for _, (verdict, _) in pairs],
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(
                category="off_topic",
                evidence=tuple(irrelevant[:3]),
                suggestion="删掉不回答问题的陈述，或补上对问题的直接回应",
            ),
        )

    async def _reason(self, question: str, score: float, irrelevant: list[str]) -> str:
        """deepeval `generate_reason.txt`：给分数写一句人话（`include_reason=False` 时跳过）。"""
        if self.reason_prompt is None:
            return ""
        raw = await ask(
            self.llm_provider,
            self.reason_prompt.render(
                score=f"{score:.2f}",
                irrelevant_statements=irrelevant or ["(无)"],
                question=question,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"reason 输出不是合法 JSON：{str(raw)[:60]!r}")
        return from_dict(_Reason, data).reason.strip()

    async def _statements(self, response: str) -> list[str]:
        raw = await ask(self.llm_provider, self.statements_prompt.render(response=clip(response)))
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"陈述拆解输出不是合法 JSON：{str(raw)[:60]!r}")
        return [
            item.strip()
            for item in from_dict(_Statements, data).statements
            if item and item.strip()
        ]

    async def _verdicts(self, question: str, statements: list[str]) -> list[tuple[str, str]]:
        """返回 `(verdict, reason)` 列表；长度必须等于陈述数（deepeval 的硬要求）。"""
        raw = await ask(
            self.llm_provider,
            self.verdicts_prompt.render(question=question, statements=statements),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"verdict 输出不是合法 JSON：{str(raw)[:60]!r}")
        items = data.get("verdicts")
        if not isinstance(items, list):
            raise ValueError(f"verdict 输出缺少 verdicts 列表：{str(raw)[:60]!r}")
        out: list[tuple[str, str]] = []
        for item in items:
            verdict = str(item.get("verdict", "")).strip().lower() if isinstance(item, dict) else ""
            if verdict not in {"yes", "no", "borderline"}:
                raise ValueError(f"非法 verdict {verdict!r}（只允许 yes/no/borderline）")
            out.append((verdict, str(item.get("reason", ""))))
        if len(out) != len(statements):
            raise ValueError(
                f"verdict 数量 {len(out)} 与陈述数 {len(statements)} 不一致"
                "（deepeval 要求一一对应）"
            )
        return out
