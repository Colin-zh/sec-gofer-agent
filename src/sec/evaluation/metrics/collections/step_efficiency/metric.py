"""StepEfficiency：同样把事办成，花了几步、走没走最直接的路径（需要 `trace`）。

与 `PlanQuality` / `PlanAdherence` 的分工：那两个看「计划好不好 / 有没有按计划走」，
这个只看**花得值不值**——步骤是否必要、路径是否最直接，**明确不看结果质量**。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.spans import trace_json
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.observability.tracing import Span
from sec.prompt import PromptDoc, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["StepEfficiency", "load_extract_task"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

_LEVELS = ["严重低效", "低效", "中等效率", "强高效", "完全高效"]


@dataclass
class _Task:
    task: str


@dataclass
class _EfficiencyIn:
    task: str
    trace: str


@dataclass
class _Efficiency:
    score: float
    reason: str = ""


def load_extract_task() -> PromptDoc:
    """`extract_task` 提示词（与 `PlanAdherence` / `TaskCompletion` 共用同一份）。"""
    return PromptDoc.load("extract_task", base=_PROMPTS)


async def extract_task(provider: ModelProvider, rendered_trace: str) -> str:
    """从轨迹抽用户任务（三个 trace 类指标共用这段逻辑）。"""
    prompt = load_extract_task()
    raw = await ask(provider, prompt.render(trace=rendered_trace, output=_Task))
    data = parse_json(raw)
    if data is None:
        raise ValueError(f"任务抽取输出不是合法 JSON：{str(raw)[:60]!r}")
    return from_dict(_Task, data).task.strip()


class StepEfficiency(Metric):
    """步骤效率：每个动作是否必要、路径是否最直接、整体效率分档（需要 `trace`）。

    解决什么问题：**花得值不值**——同样把事办成，有的一步到位，有的跑 40 次工具。
    它只看「步骤数量与路径的直接程度」，**不看结果质量**，所以和 `GoalAccuracy*`
    （成没成）、`PlanQuality`（计划好不好）、`PlanAdherence`（有没有按计划走）互补。

    Steps:

    1. 从 `trace` 根节点抽**用户任务**（1 次调用；抽不出就退化成 `user_input`）
    2. 把任务与整条轨迹交给效率审计提示词：逐条判「每步是否必要」「是否走了最直接路径」
       「整体效率分档」→ 0~1 分 + 理由（1 次调用）
    3. `strict_mode=True` 时，`< threshold` 直接归 0

    量表是**对抗性**的：只要出现多余、重复、试摄性步骤，分数就压到 ≤0.25；
    一个「好答案」也可能是 0 分，如果它是低效达成的。

    Usage:

    ```python
    from sec.evaluation import LLMTestCase, evaluate
    from sec.evaluation.metrics import StepEfficiency
    from sec.observability.tracing import Span

    trace = Span(
        name="run", kind="run", start_ms=0, duration_ms=4200,
        attrs={"input": "帮我查一下今天北京的天气，然后提醒我带伞"},
        children=(
            Span(name="get_weather", kind="tool", start_ms=10, duration_ms=800,
                 attrs={"input": {"city": "北京"}, "output": "小雨 18℃"}),
            Span(name="set_reminder", kind="tool", start_ms=820, duration_ms=200,
                 attrs={"input": {"at": "08:00", "text": "带伞"}, "output": "已设置"}),
        ),
    )
    case = LLMTestCase(
        user_input="帮我查一下今天北京的天气，然后提醒我带伞",
        response="北京今天小雨 18℃，已设置 8 点的带伞提醒。",
        trace=trace,
    )

    metric = StepEfficiency(llm_provider=provider)      # 2 次调用
    report = await evaluate([case], [metric])
    result = report.results[0].metrics[0]
    print(result.value, result.traces["task"])
    ```

    Attributes:

    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `task_prompt` / `efficiency_prompt`：抽任务、评效率的提示词
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 没有 `trace` | `error`（没有轨迹就没法数步骤） |
    | 抽不出任务且没有 `user_input` | `skipped` |
    | 判定输出不是合法 JSON / `score` 越界 | `error` |
    """

    requires_trace = True

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "step_efficiency",
        threshold: float | None = None,
    ) -> None:
        """初始化步骤效率指标。

        Parameters:

        - `llm_provider`：主模型（抽任务必用它）。`None` → 从 `settings` /
          `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`，
          效率打分改走 `judge.score`（5 档）；抽任务仍走 LLM
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `name`：报告里的指标名，默认 `"step_efficiency"`
        - `threshold`：通过阈值，默认 `0.5`
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.task_prompt = load_extract_task()
        self.efficiency_prompt = PromptDoc.load("get_execution_efficiency", base=_PROMPTS)
        self.score_prompt = PromptDoc.load("system_one_score", base=_PROMPTS)

    async def ascore(self, user_input: str, trace: Span | None = None) -> MetricResult:
        if trace is None:
            return self._result(0.0, reason="缺 trace：效率只能按执行轨迹数步骤", status="error")
        rendered = trace_json(trace)
        task = await extract_task(self.llm_provider, rendered) or (user_input or "").strip()
        if not task:
            return self._result(0.0, reason="轨迹里抽不出任务，也没有 user_input", status="skipped")

        score, reason = await self._efficiency(task, rendered)
        return self._result(min(1.0, max(0.0, score)), reason=reason, task=task)

    async def _efficiency(self, task: str, rendered: str) -> tuple[float, str]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.efficiency_prompt.render(task=task, trace=rendered, output=_Efficiency),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"效率判定输出不是合法 JSON：{str(raw)[:60]!r}")
            parsed = from_dict(_Efficiency, data)
            if not 0.0 <= float(parsed.score) <= 1.0:
                raise ValueError(f"score 必须在 0~1 之间，收到 {parsed.score!r}")
            return float(parsed.score), parsed.reason
        position = await self.judge.score(
            {"task": task, "trace": rendered},
            self.score_prompt.body,
            levels=_LEVELS,
        )
        return min(1.0, max(0.0, position / (len(_LEVELS) - 1))), ""
