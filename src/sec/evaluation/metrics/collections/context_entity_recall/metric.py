"""ContextEntityRecall：参考实体在检索上下文中的召回率（ragas 同名）。"""

from __future__ import annotations

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.context_entity_recall.util import (
    EntitiesList,
    ExtractEntitiesInput,
    ExtractEntitiesPrompt,
)
from sec.evaluation.metrics.result import MetricResult
from sec.prompt import from_dict, parse_json

__all__ = ["ContextEntityRecall"]


class ContextEntityRecall(Metric):
    def __init__(
        self, provider, name: str = "context_entity_recall", threshold: float = 0.5
    ) -> None:
        self.provider = provider
        self.name = name
        self.threshold = threshold
        self.prompt = ExtractEntitiesPrompt()

    async def ascore(self, reference: str, retrieved_contexts: tuple[str, ...]) -> MetricResult:
        ref_entities = set(await self._extract(reference))
        ctx_entities = set(await self._extract("\n".join(retrieved_contexts)))
        if not ref_entities:
            return self._result(0.0, reason="reference 无实体", status="skipped")
        recall = len(ref_entities & ctx_entities) / len(ref_entities)
        return self._result(recall)

    async def _extract(self, text: str) -> list[str]:
        try:
            raw = await ask(self.provider, self.prompt.to_string(ExtractEntitiesInput(text=text)))
            data = parse_json(raw)
            if data is None:
                return []
            return from_dict(EntitiesList, data).entities
        except Exception:  # noqa: BLE001
            return []
