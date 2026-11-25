"""PlanAdherence：执行有没有按「自己声明的计划」走（不看结果对错）。

与 `PlanQuality` 的分工：那个评**计划质量**（清晰、完整、覆盖任务），这个评**遵循度**
（跳步、插步、乱序）。两者会背离——计划写得很好但执行跑偏、计划很糙却严格执行。

评估只用 `trace`（执行轨迹）：从根节点抽任务、从 reasoning/thought 里抽计划，
再把计划与轨迹逐条比对。轨迹里抽不出计划时记 `skipped`——**没有计划不等于完全遵循**。

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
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

__all__ = ["PlanAdherence", "extract_plan"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

_LEVELS = ["不遵循", "弱遵循", "部分遵循", "强遵循", "完全遵循"]

#: 轨迹里可能承载「计划 / 思考」的 attrs 键（上游是 `reasoning` / `thought`）。
_REASONING_KEYS = ("reasoning", "thinking", "thought", "plan")


def _has_reasoning(trace: Span) -> bool:
    """轨迹里有没有任何 span 记录了推理/计划内容。"""
    from sec.evaluation.spans import spans_of

    return any(any(span.attrs.get(key) for key in _REASONING_KEYS) for span in spans_of(trace))


@lru_cache(maxsize=1)
def _plan_prompt() -> PromptDoc:
    """抽计划的提示词（模块级缓存：`PlanQuality` 不持有指标实例也能复用）。"""
    return PromptDoc.load("extract_plan", base=_PROMPTS)


async def extract_plan(
    provider: ModelProvider, rendered: str, *, prompt: PromptDoc | None = None
) -> list[str]:
    """从轨迹里抽 agent 声明的计划（`PlanAdherence` / `PlanQuality` 共用，1 次调用）。

    轨迹里没有可信证据时输出空列表——「没有计划」由调用方决定记 `skipped`，
    **不要在这里默认编一个计划**。
    """
    raw = await ask(provider, (prompt or _plan_prompt()).render(trace=rendered, output=_Plan))
    data = parse_json(raw)
    if data is None:
        raise ValueError(f"计划抽取输出不是合法 JSON：{str(raw)[:60]!r}")
    return [step.strip() for step in from_dict(_Plan, data).plan if step and step.strip()]


@dataclass
class _TraceIn:
    trace: str


@dataclass
class _Plan:
    plan: list[str]


@dataclass
class _AdherenceIn:
    user_task: str
    agent_plan: str
    trace: str


@dataclass
class _Adherence:
    score: float
    reason: str = ""


class PlanAdherence(Metric):
    """计划遵循度：agent 是否**精确且仅**按自己声明的计划执行（需要 `trace`）。

    解决什么问题：**执行有没有按计划走**——不管计划本身好坏、也不管任务成没成，
    只看「说要做的事」和「实际做的事」是否一致。跳步、插步、乱序都会扣分。

    Steps:

    1. 从 `trace` 根节点的 input 提取**用户任务**（1 次调用）
    2. 从 `trace` 的 reasoning / thought 提取 **agent 声明的计划**（1 次调用）；
       轨迹里没有可信证据 → 输出空列表
    3. 计划为空 → `skipped`（没有计划就谈不上「遵循」，不拿 1 分冒充）
    4. 计划与轨迹逐条比对：漏步 / 插步 / 乱序 → 5 档分数 + 理由（1 次调用）
    5. `strict_mode=True` 时，`< threshold` 直接归 0

    量表是**对抗性**的（沿用量表上限）：只要出现任何偏差（漏步 / 插步 / 乱序），
    最高只能到 `0.5`；完全对齐才是 `1.0`。

    Usage:

    ```python
    from sec.evaluation import LLMTestCase
    from sec.evaluation.metrics import PlanAdherence

    case = LLMTestCase(
        user_input="帮我查一下今天北京的天气，然后提醒我带伞",
        response="北京今天小雨 18℃，已设置 8 点的带伞提醒。",
        trace=span,          # 根 span（run_sample 会自动回填）
    )

    metric = PlanAdherence(llm_provider=provider)      # 3 次调用
    report = await evaluate([case], [metric])
    result = report.results[0].metrics[0]
    print(result.value, result.traces["plan"], result.traces["task"])
    ```

    Attributes:

    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `plan_prompt` / `adherence_prompt`：抽计划、评遵循度的提示词（抽任务的提示词与
      `StepEfficiency` 共用，见 `step_efficiency/prompts/extract_task.md`）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 没有 `trace`（`requires_trace=True`，入口会先拦住） | 直接调用 `ascore` 时 `error` |
    | 轨迹里抽不出计划 | `skipped`（没有计划 ≠ 完全遵循） |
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
        name: str = "plan_adherence",
        threshold: float | None = None,
    ) -> None:
        """初始化计划遵循度指标。

        Parameters:

        - `llm_provider`：主模型（抽任务/抽计划必用它）。`None` → 从 `settings` /
          `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`，
          最后那步 5 档打分改走 `judge.score`（抽任务/抽计划仍走 LLM）
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `name`：报告里的指标名，默认 `"plan_adherence"`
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
        self.plan_prompt = PromptDoc.load("extract_plan", base=_PROMPTS)
        self.adherence_prompt = PromptDoc.load("evaluate_adherence", base=_PROMPTS)
        self.score_prompt = PromptDoc.load("system_one_score", base=_PROMPTS)

    async def ascore(self, user_input: str, trace: Span | None = None) -> MetricResult:
        if trace is None:
            return self._result(0.0, reason="缺 trace：计划遵循度只能按执行轨迹评", status="error")

        rendered = trace_json(trace)
        task = await extract_task(self.llm_provider, rendered) or (user_input or "").strip()
        if not task:
            return self._result(0.0, reason="轨迹里抽不出任务，也没有 user_input", status="skipped")

        plan = await self._plan(rendered)
        if not plan:
            # 「没采集推理」和「有推理但没写计划」是两件事，别混成同一句 reason：
            # sec 的 TraceRecorder 目前**不记录 reasoning/thinking**，那种情况下
            # 无论 agent 有没有计划都抽不出来，得让用户知道是数据缺失。
            if not _has_reasoning(trace):
                return self._result(
                    0.0,
                    reason=(
                        "轨迹里没有记录 agent 的推理/计划字段（reasoning / thinking）；"
                        "当前 tracing 不采集这类内容，计划遵循度无法评"
                    ),
                    status="skipped",
                )
            return self._result(
                0.0,
                reason="轨迹里没有 agent 声明过的计划（没有计划就谈不上遵循）",
                status="skipped",
            )

        score, reason = await self._evaluate(task, plan, rendered)
        return self._result(
            min(1.0, max(0.0, score)),
            reason=reason,
            task=task,
            plan=plan,
        )

    async def _plan(self, rendered: str) -> list[str]:
        return await extract_plan(self.llm_provider, rendered, prompt=self.plan_prompt)

    async def _evaluate(self, task: str, plan: list[str], rendered: str) -> tuple[float, str]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.adherence_prompt.render(
                    user_task=task,
                    agent_plan=json.dumps(plan, ensure_ascii=False, indent=2),
                    trace=rendered,
                    output=_Adherence,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"遵循度输出不是合法 JSON：{str(raw)[:60]!r}")
            parsed = from_dict(_Adherence, data)
            if not 0.0 <= float(parsed.score) <= 1.0:
                raise ValueError(f"score 必须在 0~1 之间，收到 {parsed.score!r}")
            return float(parsed.score), parsed.reason
        # Jev：5 档有序判定 → 期望等级 / 4
        position = await self.judge.score(
            {"task": task, "plan": plan, "trace": rendered},
            self.score_prompt.body,
            levels=_LEVELS,
        )
        return min(1.0, max(0.0, position / (len(_LEVELS) - 1))), ""
