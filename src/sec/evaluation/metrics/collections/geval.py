"""GEval：通用 LLM 打分入口（DeepEval 的 G-Eval 框架）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask, clip
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.llm.providers import resolve_provider
from sec.prompt import SchemaPrompt, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["GEval"]


@dataclass
class GEvalInput:
    rubric: str
    task: str
    output: str


@dataclass
class GEvalOut:
    score: float
    reason: str = ""


class GEvalPrompt(SchemaPrompt[GEvalInput, GEvalOut]):
    """GEval 打分提示词（结构化 JSON 输出）。"""

    input_model = GEvalInput
    output_model = GEvalOut
    instruction = (
        "你是严格的评估员。rubric 是评分标准，task 是任务，output 是候选输出。"
        "先写出判断步骤，最后输出 score（0~1 的小数）和 reason（一句话）。"
    )
    examples = ()


class GEval(Metric):
    """通用 LLM 打分入口（DeepEval 的 G-Eval 框架）。

    **不是特定指标**：用 `criteria` / `steps` 现场定义一个自定义 LLM 指标，
    与 `discrete_metric` / `numeric_metric` / `ranking_metric` 同属「自定义指标入口」。

    参照 DeepEval `deepeval/metrics/g_eval/g_eval.py`（`GEval(name, criteria,
    evaluation_steps, rubric, threshold)`）：criteria/steps 二选一，name 是自定义指标名。

    **不用 token 概率加权**（DeepSeek 等 provider 不返回 logprobs）——让模型直接给 0~1。
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        criteria: str = "",
        steps: tuple[str, ...] = (),
        settings: Settings | None = None,
        name: str = "geval",
        threshold: float | None = None,
    ) -> None:
        self.llm_provider = llm_provider or resolve_provider(settings)
        self.criteria = criteria
        self.steps = steps
        self.name = name
        self._init_threshold(threshold, 0.7)

    async def ascore(self, user_input: str, response: str) -> MetricResult:
        rubric = self.criteria or "\n".join(f"{i}. {s}" for i, s in enumerate(self.steps, 1))
        if not rubric:
            return self._result(0.0, reason="未提供 criteria", status="error")
        prompt = GEvalPrompt().to_string(
            GEvalInput(rubric=rubric, task=clip(user_input), output=clip(response))
        )
        try:
            text = await ask(self.llm_provider, prompt)
        except Exception as exc:  # noqa: BLE001
            return self._result(
                0.0, reason=f"judge 调用失败: {type(exc).__name__}: {exc}", status="error"
            )
        data = parse_json(text)
        if data is None:
            return self._result(
                0.0, reason=f"judge 输出无法解析: {clip(text, 120)}", status="error"
            )
        try:
            out = from_dict(GEvalOut, data)
        except Exception:
            return self._result(
                0.0, reason=f"judge 输出无法解析: {clip(text, 120)}", status="error"
            )
        score = min(1.0, max(0.0, out.score))
        reason = out.reason
        return self._result(
            score,
            reason=reason,
            diagnosis=None
            if score >= self.threshold
            else Diagnosis(category="low_quality", suggestion=rubric, evidence=(reason,)),
        )
