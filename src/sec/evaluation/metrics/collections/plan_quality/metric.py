"""PlanQuality：只评计划本身（对齐 deepeval `PlanQualityMetric`）。

与 `PlanAdherence` 的分工：这个评**计划好不好**（完整 / 逻辑 / 最优 / 细节 / 对齐任务），
那个评**执行有没有按计划走**。两者独立——计划写得好但执行跑偏、计划很糙却严格执行。

只看 `trace`：抽任务 → 抽 agent 声明的计划 → 只对计划打分，**不看执行结果**。
轨迹里抽不出计划时记 `skipped`（上游给 1.0）——没有计划不等于计划完美。

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.plan_adherence.metric import extract_plan
from sec.evaluation.metrics.collections.step_efficiency.metric import extract_task
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.spans import trace_json
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.observability.tracing import Span
from sec.prompt import PromptDoc, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["PlanQuality"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

#: Jev 判据的档位（deepeval `plan_quality.PLAN_QUALITY_LEVELS`，从低到高）。
_LEVELS: tuple[str, ...] = (
    "计划不充分",
    "计划很弱",
    "计划够用但有缺陷",
    "计划良好",
    "计划出色",
)


@dataclass
class _PlanQualityOut:
    score: float
    reason: str = ""


class PlanQuality(Metric):
    """计划质量：agent 声明的计划本身有多好（需要 `trace`）。

    解决什么问题：**计划行不行**——计划是否覆盖任务的全部要求、步骤是否必要且有序、
    是否具体到可执行。它**只评计划**：执行得好不好属于 `PlanAdherence`，
    事情成没成属于 `GoalAccuracyComposite` / `GoalAccuracyWithReference`。

    Steps:

    1. 从 `trace` 根节点的 input 提取**用户任务**（1 次调用）
    2. 从 `trace` 的 reasoning / thought 提取 **agent 声明的计划**（1 次调用）
    3. 计划为空 → `skipped`（没有计划 ≠ 计划出色；上游给 1.0，我们不冒充）
    4. 只对计划打 5 档分：完整性 / 逻辑连贯 / 最优性 / 细节程度 / 与任务对齐（1 次调用）

    调用次数 = **3**（与 deepeval 一致；抽任务、抽计划的提示词与 `StepEfficiency` /
    `PlanAdherence` 共用）。

    Usage:

    ```python
    from sec.evaluation import LLMTestCase
    from sec.evaluation.metrics import PlanQuality
    from sec.llm.providers import resolve_provider
    from sec.observability.tracing import Span

    trace = Span(
        name="run",
        kind="run",
        start_ms=0,
        duration_ms=4200,
        attrs={"input": "帮我查一下今天北京的天气，然后提醒我带伞"},
        children=(
            Span(
                name="llm",
                kind="llm",
                start_ms=10,
                duration_ms=300,
                attrs={"reasoning": "计划：1) 查天气 2) 设 8 点提醒"},
            ),
            Span(
                name="get_weather",
                kind="tool",
                start_ms=320,
                duration_ms=800,
                attrs={"input": {"city": "北京"}, "output": "小雨 18℃"},
            ),
        ),
    )

    case = LLMTestCase(
        user_input="帮我查一下今天北京的天气，然后提醒我带伞",
        response="北京今天小雨 18℃，已设置 8 点的带伞提醒。",
        trace=trace,
    )
    provider = resolve_provider()

    metric = PlanQuality(llm_provider=provider)      # 3 次调用
    result = await metric.ascore(case.user_input, case.trace)
    print(result.value, result.status)               # 计划分，scored
    print(result.traces["task"], result.traces["plan"])
    ```

    Attributes:

    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `quality_prompt`：评计划本身的提示词（deepeval `evaluate_plan_quality` 的中文版）
    - `score_prompt`：Jev 后端的判据（对应 `_experimental_system_one_score`）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 没有 `trace`（`requires_trace=True`，入口会先拦住） | 直接调用 `ascore` 时 `error` |
    | 轨迹里抽不出计划 | `skipped`（没有计划 ≠ 计划出色） |
    | 抽不出任务 | 退化成 `user_input`（再没有就 `skipped`） |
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
        name: str = "plan_quality",
        threshold: float | None = None,
    ) -> None:
        """初始化计划质量指标。

        Parameters:

        - `llm_provider`：主模型（抽任务 / 抽计划 / 评分都用它）。`None` → 从 `settings` /
          `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`，
          最后的 5 档打分改走 `judge.score`（抽任务 / 抽计划仍走 LLM）
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `name`：报告里的指标名，默认 `"plan_quality"`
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
        self.quality_prompt = PromptDoc.load("evaluate_plan_quality", base=_PROMPTS)
        self.score_prompt = PromptDoc.load("system_one_score", base=_PROMPTS)

    async def ascore(self, user_input: str, trace: Span | None = None) -> MetricResult:
        if trace is None:
            return self._result(
                0.0, reason="缺 trace：计划质量只能按执行轨迹里的计划评", status="error"
            )

        rendered = trace_json(trace)
        task = await extract_task(self.llm_provider, rendered) or (user_input or "").strip()
        if not task:
            return self._result(0.0, reason="轨迹里抽不出任务，也没有 user_input", status="skipped")

        plan = await extract_plan(self.llm_provider, rendered)
        if not plan:
            return self._result(
                0.0,
                reason="轨迹里没有 agent 声明过的计划（没有计划就没有计划质量可评）",
                status="skipped",
            )

        score, reason = await self._evaluate(task, plan)
        return self._result(min(1.0, max(0.0, score)), reason=reason, task=task, plan=plan)

    async def _evaluate(self, task: str, plan: list[str]) -> tuple[float, str]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.quality_prompt.render(
                    user_task=task,
                    agent_plan="\n".join(plan),
                    output=_PlanQualityOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"计划质量输出不是合法 JSON：{str(raw)[:60]!r}")
            parsed = from_dict(_PlanQualityOut, data)
            if not 0.0 <= float(parsed.score) <= 1.0:
                raise ValueError(f"score 必须在 0~1 之间，收到 {parsed.score!r}")
            return float(parsed.score), parsed.reason
        # Jev：5 档有序判定 → 期望等级 / 4
        position = await self.judge.score(
            {"task": task, "plan": plan}, self.score_prompt.body, levels=list(_LEVELS)
        )
        return min(1.0, max(0.0, position / (len(_LEVELS) - 1))), ""
