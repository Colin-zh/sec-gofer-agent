"""FactualCorrectness：response 与 reference 的事实一致性（claim 双向 NLI，方案 B：judge 统一）。"""

from __future__ import annotations

import typing as t
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.factual_correctness.util import (
    ClaimDecompositionInput,
    ClaimDecompositionOutput,
    ClaimDecompositionPrompt,
)
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["FactualCorrectness"]


def _fbeta(tp: int, fp: int, fn: int, beta: float) -> float:
    precision = tp / (tp + fp + 1e-8)
    recall = tp / (tp + fn + 1e-8)
    b2 = beta**2
    return (1 + b2) * precision * recall / (b2 * precision + recall + 1e-8)


class FactualCorrectness(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        mode: t.Literal["precision", "recall", "f1"] = "f1",
        beta: float = 1.0,
        atomicity: t.Literal["low", "high"] = "low",
        coverage: t.Literal["low", "high"] = "low",
        name: str = "factual_correctness",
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
        self.beta = beta
        self.atomicity = atomicity
        self.coverage = coverage
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.decompose_prompt = ClaimDecompositionPrompt()

    async def ascore(self, response: str, reference: str) -> MetricResult:
        if not response or not reference:
            return self._result(0.0, reason="缺 response/reference", status="error")
        ref_support = await self._decompose_and_verify(response, reference)
        if not ref_support and self.mode != "precision":
            # 拆不出可核对的陈述：既非「全错」也非「全对」，是不适用
            return self._result(0.0, reason="response 里没有可核对的陈述", status="skipped")
        resp_support = (
            await self._decompose_and_verify(reference, response)
            if self.mode != "precision"
            else []
        )
        tp = sum(ref_support)
        fp = len(ref_support) - tp
        fn = len(resp_support) - sum(resp_support) if self.mode != "precision" else 0
        if self.mode == "precision":
            score = tp / (tp + fp + 1e-8)
        elif self.mode == "recall":
            score = tp / (tp + fn + 1e-8)
        else:
            score = _fbeta(tp, fp, fn, self.beta)
        return self._result(min(1.0, max(0.0, round(score, 2))))

    async def _decompose_and_verify(self, text: str, reference: str) -> list[bool]:
        claims = await self._decompose(text)
        if not claims:
            return []
        return await self._verify(claims, reference)

    async def _decompose(self, text: str) -> list[str]:
        try:
            raw = await ask(
                self.llm_provider,
                self.decompose_prompt.to_string(
                    ClaimDecompositionInput(
                        response=text, atomicity=self.atomicity, coverage=self.coverage
                    )
                ),
            )
            data = parse_json(raw)
            if data is None:
                # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
                raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
            return from_dict(ClaimDecompositionOutput, data).claims if data else []
        except Exception:  # noqa: BLE001
            raise  # 解析失败 ≠ 空：冒泡给 `_score` 记 status=\"error\"

    async def _verify(self, claims: list[str], reference: str) -> list[bool]:
        state = {"reference": reference, "claims": list(claims)}
        questions = {
            f"c{i}": {
                "type": "noul",
                "instructions": f"claims 里第 {i} 条能否由 reference 直接支持？",
                "criteria": {"true": "支持", "false": "不支持"},
            }
            for i in range(len(claims))
        }
        answers = await self.judge.decide(state, questions)
        return [float(answers[f"c{i}"]["noul"]) >= 0.5 for i in range(len(claims))]
