"""CompressionQuality：上下文压缩质量（忠实度 × 覆盖率 × 简洁度）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import SchemaPrompt, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["CompressionQuality"]


@dataclass
class TextClaimsInput:
    text: str


@dataclass
class TextClaimsOutput:
    claims: list[str] = field(default_factory=list)


class TextClaimsPrompt(SchemaPrompt[TextClaimsInput, TextClaimsOutput]):
    """把一段文本拆成独立原子信息点。"""

    input_model = TextClaimsInput
    output_model = TextClaimsOutput
    instruction = "把 text 拆成独立的原子信息点（自包含、不用代词）。只输出 claims 列表。"
    examples = ()


class CompressionQuality(Metric):
    """上下文压缩质量：忠实度 × 覆盖率 × 简洁度 的加权组合。

    评价「source → summary」这一对压缩：
    - 忠实度：summary 的 claim 是否被 source 支持（防幻觉）
    - 覆盖率：source 的关键点是否都在 summary（防丢信息）
    - 简洁度：压缩率（确定性）

    `source` = 被压缩的原文（如 `ContextManager.compact()` 里的 old_entries 文本），
    `summary` = 压缩结果。`coverage_weights` 预留（None=等权，后续支持 salience/recency）。
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "compression_quality",
        weights: tuple[float, float, float] = (0.4, 0.4, 0.2),
        threshold: float | None = None,
        coverage_weights: str | None = None,
    ) -> None:
        if len(weights) != 3 or all(w == 0 for w in weights) or any(w < 0 for w in weights):
            raise ValueError("weights 必须是三个非负权重，且至少一个非零")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self.weights = weights
        self._init_threshold(threshold, 0.5)
        self.coverage_weights = coverage_weights
        self.claim_prompt = TextClaimsPrompt()

    async def ascore(self, source: str, summary: str) -> MetricResult:
        if not source.strip() or not summary.strip():
            return self._result(0.0, reason="source/summary 不能为空", status="error")
        src_claims = await self._claims(source)
        sum_claims = await self._claims(summary)

        faithfulness = await self._faithfulness(sum_claims, source)
        coverage = await self._coverage(src_claims, summary)
        conciseness = 1.0 - min(len(summary), len(source)) / len(source)

        score = (
            faithfulness * self.weights[0]
            + coverage * self.weights[1]
            + conciseness * self.weights[2]
        ) / sum(self.weights)
        return self._result(
            min(1.0, max(0.0, score)),
            reason=(
                f"faithfulness={faithfulness:.2f} coverage={coverage:.2f} "
                f"conciseness={conciseness:.2f}"
            ),
        )

    async def _claims(self, text: str) -> list[str]:
        try:
            raw = await ask(
                self.llm_provider, self.claim_prompt.to_string(TextClaimsInput(text=text))
            )
            data = parse_json(raw)
            if data is None:
                # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
                raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
            return from_dict(TextClaimsOutput, data).claims if data else []
        except Exception:  # noqa: BLE001
            return []

    async def _faithfulness(self, claims: list[str], source: str) -> float:
        if not claims:
            return 1.0
        state = {"source": source, "claims": list(claims)}
        questions = {
            f"c{i}": {
                "type": "noul",
                "instructions": f"claims 里第 {i} 条能否由 source 直接支持？",
                "criteria": {"true": "支持", "false": "不支持"},
            }
            for i in range(len(claims))
        }
        answers = await self.judge.decide(state, questions)
        supported = sum(1 for i in range(len(claims)) if float(answers[f"c{i}"]["noul"]) >= 0.5)
        return supported / len(claims)

    async def _coverage(self, claims: list[str], summary: str) -> float:
        if not claims:
            return 1.0
        state = {"summary": summary, "claims": list(claims)}
        questions = {
            f"c{i}": {
                "type": "noul",
                "instructions": (
                    f"claims 里第 {i} 条关键信息是否在 summary 里保留（语义相同即可）？"
                ),
                "criteria": {"true": "保留", "false": "丢失"},
            }
            for i in range(len(claims))
        }
        answers = await self.judge.decide(state, questions)
        found = sum(1 for i in range(len(claims)) if float(answers[f"c{i}"]["noul"]) >= 0.5)
        return found / len(claims)
