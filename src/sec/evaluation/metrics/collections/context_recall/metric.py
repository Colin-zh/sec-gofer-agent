"""ContextRecall：reference 每条信息是否出现在实际检索里（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.context_recall.util import (
    ReferenceClaimInput,
    ReferenceClaimOutput,
    ReferenceClaimPrompt,
)
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["ContextRecall"]


class ContextRecall(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "context_recall",
        threshold: float | None = None,
    ) -> None:
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 0.7)
        self.claim_prompt = ReferenceClaimPrompt()

    async def ascore(
        self,
        user_input: str,
        retrieved_contexts: tuple[str, ...],
        reference: str | None,
    ) -> MetricResult:
        if not reference:
            return self._result(0.0, reason="用例没标 reference，不适用", status="skipped")
        retrieved = retrieved_contexts or ()
        if not retrieved:
            return self._result(
                0.0,
                reason="没有检索到任何内容",
                diagnosis=Diagnosis(category="retrieval_miss", suggestion="先检索再回答"),
            )
        claims = await self._split(reference)
        if not claims:
            return self._result(0.0, reason="无法拆分 reference", status="error")
        state = {"reference": reference, "claims": list(claims), "retrieved": list(retrieved)}
        questions = {
            f"c{i}": {
                "type": "noul",
                "instructions": f"claims 里第 {i} 条能否在 retrieved 里找到（语义相同即可）？",
                "criteria": {"true": "找到", "false": "没找到"},
            }
            for i in range(len(claims))
        }
        answers = await self.judge.decide(state, questions)
        found = sum(1 for i in range(len(claims)) if float(answers[f"c{i}"]["noul"]) >= 0.5)
        score = found / len(claims)
        missing = tuple(
            claims[i] for i in range(len(claims)) if float(answers[f"c{i}"]["noul"]) < 0.5
        )
        return self._result(
            score,
            reason=""
            if score >= self.threshold
            else f"{len(claims) - found}/{len(claims)} 条没检索到",
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(
                category="retrieval_miss", evidence=missing, suggestion="扩大检索范围或改写查询"
            ),
        )

    async def _split(self, reference: str) -> list[str]:
        try:
            raw = await ask(
                self.llm_provider, self.claim_prompt.to_string(ReferenceClaimInput(text=reference))
            )
            data = parse_json(raw)
            if data is None:
                # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
                raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
            return from_dict(ReferenceClaimOutput, data).claims if data else []
        except Exception:  # noqa: BLE001
            raise  # 解析失败 ≠ 空：冒泡给 `_score` 记 status=\"error\"
