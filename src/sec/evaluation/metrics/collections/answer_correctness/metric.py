"""AnswerCorrectness：事实正确性(F1) 与语义相似度的加权组合（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask, cosine
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.answer_correctness.util import (
    ClassificationWithReason,
    StatementGeneratorInput,
    StatementGeneratorOutput,
    StatementGeneratorPrompt,
)
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.llm.embedding import Embedder

__all__ = ["AnswerCorrectness"]


class AnswerCorrectness(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        embedder: Embedder | None = None,
        name: str = "answer_correctness",
        weights: tuple[float, float] = (0.75, 0.25),
        beta: float = 1.0,
        threshold: float | None = None,
    ) -> None:
        if len(weights) != 2 or all(w == 0 for w in weights) or any(w < 0 for w in weights):
            raise ValueError("weights 必须是两个非负权重，且至少一个非零")
        if weights[1] > 0 and embedder is None:
            raise ValueError("similarity 权重 > 0 时必须提供 embedder")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.embedder = embedder
        self.name = name
        self.weights = weights
        self.beta = beta
        self._init_threshold(threshold, 0.5)
        self.statement_prompt = StatementGeneratorPrompt()

    async def ascore(self, user_input: str, response: str, reference: str) -> MetricResult:
        resp_stmts = await self._statements(user_input, response)
        ref_stmts = await self._statements(user_input, reference)
        if not resp_stmts or not ref_stmts:
            # 拆不出陈述就没法比对事实（以前直接给 factuality=1.0，等于白送满分）
            return self._result(
                0.0, reason="response/reference 里没有可比对的陈述", status="skipped"
            )
        cls = await self._classify(user_input, resp_stmts, ref_stmts)
        factuality = self._f1(cls)
        similarity = await self._similarity(response, reference) if self.weights[1] > 0 else 0.0
        score = (factuality * self.weights[0] + similarity * self.weights[1]) / sum(self.weights)
        return self._result(min(1.0, max(0.0, score)))

    async def _statements(self, question: str, text: str) -> list[str]:
        try:
            raw = await ask(
                self.llm_provider,
                self.statement_prompt.to_string(
                    StatementGeneratorInput(question=question, answer=text)
                ),
            )
            data = parse_json(raw)
            if data is None:
                # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
                raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
            if data is None:
                return []
            return from_dict(StatementGeneratorOutput, data).statements
        except Exception:  # noqa: BLE001
            raise  # 解析失败 ≠ 空：冒泡给 `_score` 记 status=\"error\"

    async def _classify(
        self, question: str, answer: list[str], ground_truth: list[str]
    ) -> ClassificationWithReason:
        state = {"question": question, "answer": answer, "ground_truth": ground_truth}
        ans_qs = {
            f"a{i}": {
                "type": "noul",
                "instructions": f"answer 里第 {i} 条陈述与 ground_truth 一致吗？",
                "criteria": {"true": "一致", "false": "不一致"},
            }
            for i in range(len(answer))
        }
        gt_qs = {
            f"g{i}": {
                "type": "noul",
                "instructions": f"ground_truth 里第 {i} 条陈述被 answer 覆盖了吗？",
                "criteria": {"true": "覆盖", "false": "未覆盖"},
            }
            for i in range(len(ground_truth))
        }
        answers = await self.judge.decide(state, {**ans_qs, **gt_qs})
        tp = [answer[i] for i in range(len(answer)) if float(answers[f"a{i}"]["noul"]) >= 0.5]
        fp = [answer[i] for i in range(len(answer)) if float(answers[f"a{i}"]["noul"]) < 0.5]
        fn = [
            ground_truth[i]
            for i in range(len(ground_truth))
            if float(answers[f"g{i}"]["noul"]) < 0.5
        ]
        return ClassificationWithReason(TP=tp, FP=fp, FN=fn)

    def _f1(self, cls: ClassificationWithReason) -> float:
        tp, fp, fn = len(cls.TP), len(cls.FP), len(cls.FN)
        precision = 1.0 if tp + fp == 0 and fn == 0 else (tp / (tp + fp) if tp + fp else 0.0)
        recall = 1.0 if tp + fn == 0 and fp == 0 else (tp / (tp + fn) if tp + fn else 0.0)
        if precision + recall == 0:
            return 0.0
        b2 = self.beta**2
        return (1 + b2) * precision * recall / (b2 * precision + recall)

    async def _similarity(self, response: str, reference: str) -> float:
        assert self.embedder is not None
        vectors = await self.embedder.embed([response, reference])
        return max(0.0, min(1.0, cosine(vectors[0], vectors[1])))
