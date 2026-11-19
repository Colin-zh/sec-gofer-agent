"""Faithfulness：输出的每个 claim 是否被检索到的上下文支持（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.faithfulness.util import (
    StatementGeneratorInput,
    StatementGeneratorOutput,
    StatementGeneratorPrompt,
)
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["Faithfulness"]


class Faithfulness(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "faithfulness",
        threshold: float = 0.8,
    ) -> None:
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self.threshold = threshold
        self.statement_prompt = StatementGeneratorPrompt()

    async def ascore(
        self,
        user_input: str,
        response: str,
        retrieved_contexts: tuple[str, ...],
    ) -> MetricResult:
        if not retrieved_contexts:
            return self._result(0.0, reason="无检索上下文，不适用", status="skipped")
        statements = await self._statements(user_input, response)
        if not statements:
            return self._result(1.0, reason="输出无 claim")
        context = "\n".join(retrieved_contexts)
        verdicts = await self._verify(statements, context)
        supported = sum(verdicts)
        score = supported / len(statements)
        unsupported = tuple(s for s, v in zip(statements, verdicts, strict=False) if not v)
        return self._result(
            score,
            reason=""
            if score >= self.threshold
            else f"{len(statements) - supported}/{len(statements)} 个 claim 无依据",
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(
                category="unsupported_claim",
                evidence=unsupported,
                suggestion="只使用上下文里的内容，不要推断或补充外部知识",
            ),
        )

    async def _statements(self, question: str, response: str) -> list[str]:
        try:
            raw = await ask(
                self.llm_provider,
                self.statement_prompt.to_string(
                    StatementGeneratorInput(question=question, answer=response)
                ),
            )
            data = parse_json(raw)
            return from_dict(StatementGeneratorOutput, data).statements if data else []
        except Exception:  # noqa: BLE001
            return []

    async def _verify(self, statements: list[str], context: str) -> list[bool]:
        state = {"context": context, "statements": list(statements)}
        questions = {
            f"s{i}": {
                "type": "noul",
                "instructions": f"statements 里第 {i} 条能否由 context 直接支持？",
                "criteria": {"true": "支持", "false": "不支持"},
            }
            for i in range(len(statements))
        }
        answers = await self.judge.decide(state, questions)
        return [float(answers[f"s{i}"]["noul"]) >= 0.5 for i in range(len(statements))]
