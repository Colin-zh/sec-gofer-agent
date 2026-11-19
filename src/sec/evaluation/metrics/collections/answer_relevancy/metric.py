"""AnswerRelevancy：从答案反推问题，与原任务的语义相似度（ragas 同名）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask, bigram_coverage, clip, cosine
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.answer_relevancy.util import QuestionReversePrompt
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.llm.providers import resolve_provider

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.llm.embedding import Embedder

__all__ = ["AnswerRelevancy"]


class AnswerRelevancy(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        embedder: Embedder | None = None,
        settings: Settings | None = None,
        name: str = "answer_relevancy",
        threshold: float = 0.5,
    ) -> None:
        self.llm_provider = llm_provider or resolve_provider(settings)
        self.embedder = embedder
        self.name = name
        self.threshold = threshold
        self.prompt = QuestionReversePrompt()

    async def ascore(self, user_input: str, response: str) -> MetricResult:
        if not response.strip():
            return self._result(0.0, reason="输出为空", status="error")
        prompt = self.prompt.format(response=clip(response))
        try:
            text = await ask(self.llm_provider, prompt)
        except Exception as exc:  # noqa: BLE001
            return self._result(
                0.0, reason=f"judge 调用失败: {type(exc).__name__}: {exc}", status="error"
            )
        questions = [line.strip(" -•\t") for line in text.splitlines() if line.strip()]
        if not questions:
            return self._result(0.0, reason="无法反推问题", status="error")
        score = await self._similarity(user_input, questions)
        return self._result(
            score,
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
            return min(1.0, max(bigram_coverage(task, q) for q in questions))
        vectors = await self.embedder.embed([task, *questions])
        base = vectors[0]
        sims = [cosine(base, v) for v in vectors[1:]]
        return min(1.0, max(0.0, max(sims)))
