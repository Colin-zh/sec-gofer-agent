"""SummaryScore：摘要的信息覆盖（QA）+ 简洁度（ragas 同名）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.summary_score.util import (
    AnswersGenerated,
    ExtractedKeyphrases,
    ExtractedKeyphrasesInput,
    ExtractKeyphrasesPrompt,
    GenerateAnswersInput,
    GenerateAnswersPrompt,
    GenerateQuestionsInput,
    GenerateQuestionsPrompt,
    QuestionsGenerated,
)
from sec.evaluation.metrics.result import MetricResult
from sec.llm.providers import resolve_provider
from sec.prompt import from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["SummaryScore"]


class SummaryScore(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        length_penalty: bool = True,
        coeff: float = 0.5,
        settings: Settings | None = None,
        name: str = "summary_score",
        threshold: float | None = None,
    ) -> None:
        if not (0.0 <= coeff <= 1.0):
            raise ValueError("coeff 必须在 0~1")
        self.llm_provider = llm_provider or resolve_provider(settings)
        self.length_penalty = length_penalty
        self.coeff = coeff
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.extract_prompt = ExtractKeyphrasesPrompt()
        self.questions_prompt = GenerateQuestionsPrompt()
        self.answers_prompt = GenerateAnswersPrompt()

    async def ascore(self, reference_contexts: tuple[str, ...], response: str) -> MetricResult:
        if not reference_contexts or not response.strip():
            return self._result(0.0, reason="缺 reference_contexts/response", status="error")
        text = "\n".join(reference_contexts)
        keyphrases = await self._extract(text)
        questions = await self._questions(text, keyphrases)
        answers = await self._answers(response, questions)
        qa_score = sum(1 for a in answers if a.strip() == "1") / len(answers) if answers else 0.0
        if self.length_penalty:
            conciseness = 1 - min(len(response), len(text)) / (len(text) + 1e-10)
            score = qa_score * (1 - self.coeff) + conciseness * self.coeff
        else:
            score = qa_score
        return self._result(min(1.0, max(0.0, score)))

    async def _extract(self, text: str) -> list[str]:
        return await self._gen(
            self.extract_prompt,
            ExtractedKeyphrasesInput(text=text),
            ExtractedKeyphrases,
            "keyphrases",
        )

    async def _questions(self, text: str, keyphrases: list[str]) -> list[str]:
        return await self._gen(
            self.questions_prompt,
            GenerateQuestionsInput(text=text, keyphrases=keyphrases),
            QuestionsGenerated,
            "questions",
        )

    async def _answers(self, summary: str, questions: list[str]) -> list[str]:
        return await self._gen(
            self.answers_prompt,
            GenerateAnswersInput(summary=summary, questions=questions),
            AnswersGenerated,
            "answers",
        )

    async def _gen(self, prompt, inp, output_cls, field: str) -> list[str]:
        try:
            raw = await ask(self.llm_provider, prompt.to_string(inp))
            data = parse_json(raw)
            if data is None:
                # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
                raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
            if data is None:
                return []
            return getattr(from_dict(output_cls, data), field)
        except Exception:  # noqa: BLE001
            raise  # 解析失败 ≠ 空：冒泡给 `_score` 记 status=\"error\"
