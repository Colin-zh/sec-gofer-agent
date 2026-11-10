"""LLM 指标（P1）：`GEval` / `Faithfulness` / `AnswerRelevancy`。

三个指标都**失败不抛异常**（返回 `score=0.0` + reason）——一次 judge 调用失败
不该让整个 case 的评估中断。

所有调用用 `CallKind.EVALUATION_JUDGE` 记账，这样「评估花掉的钱」和
「被测 Agent 花掉的钱」在 `model_calls` 里能分开统计。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sec.evaluation.dataset import CaseRun
from sec.evaluation.metric import Diagnosis, MetricResult
from sec.llm.calls import CallKind, call_kind
from sec.messages.message import AnyMessage, Message

if TYPE_CHECKING:
    from sec.llm.base import ModelProvider
    from sec.llm.embedding import Embedder


__all__ = [
    "AnswerRelevancy",
    "ContextPrecision",
    "ContextRecall",
    "Faithfulness",
    "GEval",
]


async def _ask(provider: ModelProvider, prompt: str) -> str:
    """一次 judge 调用（带 `CallKind` 标记）。"""
    with call_kind(CallKind.EVALUATION_JUDGE):
        response = await provider.complete([Message.user(prompt)])
    return response.text or ""


def _parse_json(text: str) -> dict[str, object] | None:
    """容错解析：模型常在 JSON 外面加解释 / 代码块。"""
    match = re.search(r"\{.*\}", text, re.S)
    if match is None:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _clip(text: str, limit: int = 4000) -> str:
    return text if len(text) <= limit else text[:limit] + "\n…（截断）"


# ── GEval ───────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class GEval:
    """按自然语言标准打分（DeepEval 的 G-Eval 思路）。

    **不用 token 概率加权**（DeepSeek 等 provider 不返回 logprobs）——
    让模型先输出判断步骤，最后给 0~1 的分数。
    """

    provider: ModelProvider
    criteria: str = ""
    steps: tuple[str, ...] = ()
    name: str = "geval"
    threshold: float = 0.7

    async def measure(self, run: CaseRun) -> MetricResult:
        rubric = self.criteria or "\n".join(f"{i}. {s}" for i, s in enumerate(self.steps, 1))
        if not rubric:
            return MetricResult(
                metric=self.name, score=0.0, threshold=self.threshold, reason="未提供 criteria"
            )
        prompt = (
            "你是严格的评估员。按下面的标准给候选输出打分。\n\n"
            f"## 评分标准\n{rubric}\n\n"
            f"## 任务\n{_clip(run.case.task)}\n\n"
            f"## 候选输出\n{_clip(run.output)}\n\n"
            "先写出判断步骤，最后一行只输出 JSON："
            '{"score": <0~1 的小数>, "reason": "<一句话>"}'
        )
        try:
            text = await _ask(self.provider, prompt)
        except Exception as exc:  # noqa: BLE001 — judge 失败不中断整批
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 调用失败: {type(exc).__name__}: {exc}",
            )
        data = _parse_json(text)
        if data is None or not isinstance(data.get("score"), (int, float)):
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 输出无法解析: {_clip(text, 120)}",
            )
        score = min(1.0, max(0.0, float(data["score"])))  # type: ignore[arg-type]
        reason = str(data.get("reason") or "")
        return MetricResult(
            metric=self.name,
            score=score,
            threshold=self.threshold,
            reason=reason,
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(category="low_quality", suggestion=rubric, evidence=(reason,)),
        )


# ── Faithfulness ────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Faithfulness:
    """输出的每个 claim 是否被检索到的上下文支持。

    没有 `retrieval_context` 时返回 `score=1.0` + 说明（不适用，而不是失败）。
    """

    provider: ModelProvider
    name: str = "faithfulness"
    threshold: float = 0.8

    async def measure(self, run: CaseRun) -> MetricResult:
        context = run.retrieval_context or run.case.context
        if not context:
            return MetricResult(
                metric=self.name,
                score=1.0,
                threshold=self.threshold,
                reason="无检索上下文，不适用（不计入失败）",
            )
        prompt = (
            "把「候选输出」拆成独立的 claim，逐个判断能否由「上下文」直接支持。\n\n"
            f"## 上下文\n{_clip(chr(10).join(context))}\n\n"
            f"## 候选输出\n{_clip(run.output)}\n\n"
            "最后一行只输出 JSON："
            '{"supported": <被支持的 claim 数>, "total": <claim 总数>, '
            '"unsupported": ["<claim>", ...]}'
        )
        try:
            text = await _ask(self.provider, prompt)
        except Exception as exc:  # noqa: BLE001
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 调用失败: {type(exc).__name__}: {exc}",
            )
        data = _parse_json(text)
        if data is None:
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 输出无法解析: {_clip(text, 120)}",
            )
        total = data.get("total")
        supported = data.get("supported")
        if not isinstance(total, int) or not isinstance(supported, int) or total < 0:
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 输出无法解析: {_clip(text, 120)}",
            )
        if total == 0:
            return MetricResult(
                metric=self.name, score=1.0, threshold=self.threshold, reason="输出无 claim"
            )
        score = min(1.0, max(0.0, supported / total))
        raw_unsupported = data.get("unsupported")
        unsupported = (
            tuple(str(x) for x in raw_unsupported) if isinstance(raw_unsupported, list) else ()
        )
        return MetricResult(
            metric=self.name,
            score=score,
            threshold=self.threshold,
            reason=""
            if score >= self.threshold
            else f"{total - supported}/{total} 个 claim 无依据",
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(
                category="unsupported_claim",
                evidence=unsupported,
                suggestion="只使用上下文里的内容，不要推断或补充外部知识",
            ),
        )


# ── AnswerRelevancy ─────────────────────────────────────


@dataclass(frozen=True, slots=True)
class AnswerRelevancy:
    """从答案反推问题，与原 task 的语义相似度（RAGAS 做法）。

    需要 `embedder`；不传时退化为「judge 直接给相关性分数」。
    """

    provider: ModelProvider
    embedder: Embedder | None = None
    name: str = "answer_relevancy"
    # 无 embedder 时用字符 bigram 覆盖率（对中文比按空格切词可靠），
    # 这种粗糙近似下阈值应更松；有 embedder 时可调到 0.8。
    threshold: float = 0.5

    async def measure(self, run: CaseRun) -> MetricResult:
        if not run.output.strip():
            return MetricResult(
                metric=self.name, score=0.0, threshold=self.threshold, reason="输出为空"
            )
        prompt = (
            "根据「候选输出」反推 3 个它可能在回答的问题，每个一行，不要编号。\n\n"
            f"## 候选输出\n{_clip(run.output)}"
        )
        try:
            text = await _ask(self.provider, prompt)
        except Exception as exc:  # noqa: BLE001
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 调用失败: {type(exc).__name__}: {exc}",
            )
        questions = [line.strip(" -•\t") for line in text.splitlines() if line.strip()]
        if not questions:
            return MetricResult(
                metric=self.name, score=0.0, threshold=self.threshold, reason="无法反推问题"
            )
        score = await self._similarity(run.case.task, questions)
        return MetricResult(
            metric=self.name,
            score=score,
            threshold=self.threshold,
            reason="" if score >= self.threshold else f"反推问题与原任务相似度 {score:.2f}",
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(
                category="off_topic",
                evidence=tuple(questions[:3]),
                suggestion="直接回答用户问的那件事",
            ),
        )

    async def _similarity(self, task: str, questions: list[str]) -> float:
        if self.embedder is None:
            # 无 embedder：字符 bigram 覆盖率（便宜、粗糙，但确定性、对中文有效）
            return min(1.0, max(_bigram_coverage(task, q) for q in questions))
        vectors = await self.embedder.embed([task, *questions])
        base = vectors[0]
        sims = [_cosine(base, v) for v in vectors[1:]]
        return min(1.0, max(0.0, max(sims)))


def _bigram_coverage(task: str, question: str) -> float:
    """`question` 的字符 bigram 有多大比例出现在 `task` 里（对中文有效）。"""

    def _bigrams(text: str) -> set[str]:
        flat = "".join(text.lower().split())
        if len(flat) < 2:
            return {flat} if flat else set()
        return {flat[i : i + 2] for i in range(len(flat) - 1)}

    q, t = _bigrams(question), _bigrams(task)
    return len(q & t) / len(q) if q else 0.0


def _cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


# 抑制未使用告警（`AnyMessage` 供类型标注扩展用）
_ = AnyMessage


# ── P2：两个 RAG 检索指标 ───────────────────────────────


@dataclass(frozen=True, slots=True)
class ContextPrecision:
    """检索到的 chunk 里，**相关的**是否排在前面（类似 MAP@k）。

    比「相关数 / 总数」更有用：它惩罚「先给一堆噪音、答案埋在最后」。
    """

    provider: ModelProvider
    name: str = "context_precision"
    threshold: float = 0.7

    async def measure(self, run: CaseRun) -> MetricResult:
        chunks = run.retrieval_context or run.case.context
        if not chunks:
            return MetricResult(
                metric=self.name,
                score=1.0,
                threshold=self.threshold,
                reason="无检索上下文，不适用（不计入失败）",
            )
        numbered = "\n".join(f"[{i}] {_clip(c, 400)}" for i, c in enumerate(chunks))
        prompt = (
            "判断每个检索片段是否与问题相关。\n\n"
            f"## 问题\n{_clip(run.case.task)}\n\n"
            f"## 片段（按检索顺序）\n{numbered}\n\n"
            '最后一行只输出 JSON：{"relevant": [true, false, ...]}（长度必须等于片段数）'
        )
        try:
            text = await _ask(self.provider, prompt)
        except Exception as exc:  # noqa: BLE001
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 调用失败: {type(exc).__name__}: {exc}",
            )
        data = _parse_json(text)
        flags = data.get("relevant") if data else None
        if not isinstance(flags, list) or len(flags) != len(chunks):
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 输出无法解析: {_clip(text, 120)}",
            )
        hits = [i for i, ok in enumerate(flags) if ok]
        if not hits:
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason="所有片段都不相关",
                diagnosis=Diagnosis(category="retrieval_noise", suggestion="检索条件过宽"),
            )
        # MAP：每个相关位置前的精度均值
        precision_sum = 0.0
        seen = 0
        for i, ok in enumerate(flags):
            if ok:
                seen += 1
                precision_sum += seen / (i + 1)
        score = precision_sum / len(hits)
        return MetricResult(
            metric=self.name,
            score=score,
            threshold=self.threshold,
            reason="" if score >= self.threshold else f"相关片段平均位置靠后（MAP={score:.2f}）",
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(category="retrieval_ranking", evidence=tuple(str(i) for i in hits[:5])),
        )


@dataclass(frozen=True, slots=True)
class ContextRecall:
    """`case.context`（goldens）里的每个 claim 是否出现在实际检索里。"""

    provider: ModelProvider
    name: str = "context_recall"
    threshold: float = 0.7

    async def measure(self, run: CaseRun) -> MetricResult:
        goldens = run.case.context
        if not goldens:
            return MetricResult(
                metric=self.name,
                score=1.0,
                threshold=self.threshold,
                reason="用例没标 goldens，不适用（不计入失败）",
            )
        retrieved = run.retrieval_context or ()
        if not retrieved:
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason="没有检索到任何内容",
                diagnosis=Diagnosis(category="retrieval_miss", suggestion="先检索再回答"),
            )
        prompt = (
            "判断每条「应检索到的信息」能否在实际检索片段中找到（语义相同即可）。\n\n"
            f"## 应检索到的信息\n{_clip(chr(10).join(goldens))}\n\n"
            f"## 实际检索片段\n{_clip(chr(10).join(retrieved))}\n\n"
            '最后一行只输出 JSON：{"found": <找到的条数>, "total": <总条数>, '
            '"missing": ["..."]}'
        )
        try:
            text = await _ask(self.provider, prompt)
        except Exception as exc:  # noqa: BLE001
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 调用失败: {type(exc).__name__}: {exc}",
            )
        data = _parse_json(text)
        if data is None:
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 输出无法解析: {_clip(text, 120)}",
            )
        found, total = data.get("found"), data.get("total")
        if not isinstance(found, int) or not isinstance(total, int) or total <= 0:
            return MetricResult(
                metric=self.name,
                score=0.0,
                threshold=self.threshold,
                reason=f"judge 输出无法解析: {_clip(text, 120)}",
            )
        score = min(1.0, max(0.0, found / total))
        raw_missing = data.get("missing")
        missing = tuple(str(x) for x in raw_missing) if isinstance(raw_missing, list) else ()
        return MetricResult(
            metric=self.name,
            score=score,
            threshold=self.threshold,
            reason="" if score >= self.threshold else f"{total - found}/{total} 条没检索到",
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(
                category="retrieval_miss", evidence=missing, suggestion="扩大检索范围或改写查询"
            ),
        )
