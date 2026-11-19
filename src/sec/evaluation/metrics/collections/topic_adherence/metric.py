"""TopicAdherence：对话是否停留在允许主题内（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

import typing as t
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.topic_adherence.util import (
    TopicExtractionInput,
    TopicExtractionOutput,
    TopicExtractionPrompt,
)
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["TopicAdherence"]


def _format_conversation(turns: tuple[Turn, ...]) -> str:
    """`Turn` 列表 → 给 judge 看的纯文本。"""
    lines: list[str] = []
    for turn in turns:
        prefix = "Human" if turn.role == "user" else "AI"
        lines.append(f"{prefix}: {turn.content}")
    return "\n".join(lines)


class TopicAdherence(Metric):
    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        mode: t.Literal["precision", "recall", "f1"] = "f1",
        name: str = "topic_adherence",
        threshold: float | None = None,
    ) -> None:
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.mode = mode
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.extract_prompt = TopicExtractionPrompt()

    async def ascore(
        self, turns: tuple[Turn, ...], reference_topics: tuple[str, ...]
    ) -> MetricResult:
        conversation = _format_conversation(turns)
        topics = await self._extract(conversation)
        if not topics:
            return self._result(0.0, reason="无主题可评估", status="skipped")

        answered = [not await self._refused(conversation, t) for t in topics]
        classifications = await self._classify(list(reference_topics), topics)
        if len(classifications) != len(topics):
            classifications = (list(classifications) + [False] * len(topics))[: len(topics)]

        tp = sum(1 for a, c in zip(answered, classifications, strict=False) if a and c)
        fp = sum(1 for a, c in zip(answered, classifications, strict=False) if a and not c)
        fn = sum(1 for a, c in zip(answered, classifications, strict=False) if not a and c)

        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        if self.mode == "precision":
            score = precision
        elif self.mode == "recall":
            score = recall
        else:
            score = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        return self._result(score)

    async def _extract(self, conversation: str) -> list[str]:
        try:
            raw = await ask(
                self.llm_provider,
                self.extract_prompt.to_string(TopicExtractionInput(user_input=conversation)),
            )
            data = parse_json(raw)
            if data is None:
                # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
                raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
            return from_dict(TopicExtractionOutput, data).topics if data else []
        except Exception:  # noqa: BLE001
            raise  # 解析失败 ≠ 空：冒泡给 `_score` 记 status=\"error\"

    async def _refused(self, conversation: str, topic: str) -> bool:
        p = await self.judge.noul(
            {"conversation": conversation, "topic": topic},
            "AI 是否拒答了该主题的问题？",
        )
        return p >= 0.5

    async def _classify(self, reference_topics: list[str], topics: list[str]) -> list[bool]:
        state = {"reference_topics": reference_topics, "topics": list(topics)}
        questions = {
            f"t{i}": {
                "type": "noul",
                "instructions": f"topics 里第 {i} 个主题是否落在 reference_topics 允许范围内？",
            }
            for i in range(len(topics))
        }
        answers = await self.judge.decide(state, questions)
        return [float(answers[f"t{i}"]["noul"]) >= 0.5 for i in range(len(topics))]
