"""NoiseSensitivity：对相关/无关噪声上下文的错误敏感度（ragas 同名，方案 B：judge 统一）。"""

from __future__ import annotations

import typing as t
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.noise_sensitivity.util import (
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

__all__ = ["NoiseSensitivity"]


class NoiseSensitivity(Metric):
    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        mode: t.Literal["relevant", "irrelevant"] = "relevant",
        name: str = "noise_sensitivity",
        threshold: float | None = None,
    ) -> None:
        if mode not in ("relevant", "irrelevant"):
            raise ValueError("mode 必须是 'relevant' 或 'irrelevant'")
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
        self.lower_is_better = True  # 越低越好：噪声敏感度 <= threshold 算通过
        self.statement_prompt = StatementGeneratorPrompt()

    async def ascore(
        self,
        user_input: str,
        response: str,
        reference: str,
        retrieved_contexts: tuple[str, ...],
    ) -> MetricResult:
        if not (user_input and response and reference and retrieved_contexts):
            return self._result(
                0.0, reason="缺 user_input/response/reference/retrieved_contexts", status="error"
            )

        gt_stmts = await self._statements(reference, user_input)
        ans_stmts = await self._statements(response, user_input)

        gt_by_ctx: list[list[bool]] = []
        ans_by_ctx: list[list[bool]] = []
        for ctx in retrieved_contexts:
            gt_by_ctx.append(await self._verify(gt_stmts, ctx))
            ans_by_ctx.append(await self._verify(ans_stmts, ctx))
        gt2ans = await self._verify(ans_stmts, reference)

        relevant_retrieved = [any(gt_by_ctx[c]) for c in range(len(retrieved_contexts))]
        relevant_faithful = [
            any(relevant_retrieved[c] and ans_by_ctx[c][i] for c in range(len(retrieved_contexts)))
            for i in range(len(ans_stmts))
        ]
        incorrect = [not v for v in gt2ans]

        if self.mode == "irrelevant":
            irrelevant_retrieved = [not r for r in relevant_retrieved]
            irrelevant_faithful = [
                any(
                    irrelevant_retrieved[c] and ans_by_ctx[c][i]
                    for c in range(len(retrieved_contexts))
                )
                for i in range(len(ans_stmts))
            ]
            flags = [
                irrelevant_faithful[i] and not relevant_faithful[i] and incorrect[i]
                for i in range(len(ans_stmts))
            ]
        else:
            flags = [relevant_faithful[i] and incorrect[i] for i in range(len(ans_stmts))]

        if not flags:
            return self._result(0.0, reason="无法评估（无陈述）", status="skipped")
        return self._result(sum(flags) / len(flags))

    async def _statements(self, text: str, question: str) -> list[str]:
        try:
            raw = await ask(
                self.llm_provider,
                self.statement_prompt.to_string(
                    StatementGeneratorInput(question=question, text=text)
                ),
            )
            data = parse_json(raw)
            if data is None:
                # 解析失败 ≠ 空：冒泡给 `_score` 记 status="error"
                raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
            return from_dict(StatementGeneratorOutput, data).statements if data else []
        except Exception:  # noqa: BLE001
            return []

    async def _verify(self, statements: list[str], context: str) -> list[bool]:
        if not statements:
            return []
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
