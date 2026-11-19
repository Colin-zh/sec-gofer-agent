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
        self._init_threshold(threshold, 0.8)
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
            # 合法但空（模型确实没给 claim）→ 不适用；解析失败会在上面冒泡成 error
            return self._result(0.0, reason="输出里没有可核对的 claim", status="skipped")
        context = "\n".join(retrieved_contexts)
        verdicts = await self._verify(statements, context)
        supported = sum(verdicts)
        total = len(statements)
        score = supported / total
        unsupported = tuple(s for s, v in zip(statements, verdicts, strict=False) if not v)
        passed = score >= self.threshold
        # **通过时也给 reason / traces**：只看一个 1.0 说不出「凭什么是 1.0」，
        # 而逐条 claim 的支持情况才是复核、调 prompt、定位检索问题的原料。
        return self._result(
            score,
            reason=(
                f"{supported}/{total} 个 claim 都被上下文支持"
                if passed
                else f"{total - supported}/{total} 个 claim 无依据：" + "；".join(unsupported)
            ),
            diagnosis=None
            if passed
            else Diagnosis(
                category="unsupported_claim",
                evidence=unsupported,
                suggestion="只使用上下文里的内容，不要推断或补充外部知识",
            ),
            claims=tuple(statements),
            verdicts=tuple(bool(v) for v in verdicts),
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
            if data is None:
                # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
                raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
            return from_dict(StatementGeneratorOutput, data).statements if data else []
        except Exception:  # noqa: BLE001
            raise  # 解析失败 ≠ 空：冒泡给 `_score` 记 status=\"error\"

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
