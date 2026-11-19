"""ContextEntityRecall：参考实体在检索上下文中的召回率（ragas 同名）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.context_entity_recall.util import (
    EntitiesList,
    ExtractEntitiesInput,
    ExtractEntitiesPrompt,
)
from sec.evaluation.metrics.result import MetricResult
from sec.llm.providers import resolve_provider
from sec.prompt import from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["ContextEntityRecall"]


class ContextEntityRecall(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        settings: Settings | None = None,
        name: str = "context_entity_recall",
        threshold: float | None = None,
    ) -> None:
        self.llm_provider = llm_provider or resolve_provider(settings)
        self.name = name
        self._init_threshold(threshold, 0.5)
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
            raw = await ask(
                self.llm_provider, self.prompt.to_string(ExtractEntitiesInput(text=text))
            )
            data = parse_json(raw)
            if data is None:
                # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
                raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
            if data is None:
                return []
            return from_dict(EntitiesList, data).entities
        except Exception:  # noqa: BLE001
            raise  # 解析失败 ≠ 空：冒泡给 `_score` 记 status=\"error\"
