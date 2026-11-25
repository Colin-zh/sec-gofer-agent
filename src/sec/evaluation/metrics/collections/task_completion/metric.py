"""TaskCompletion：用户交代的任务到底完成没（trace 优先，退化到 input/response/tools）。

与 `GoalAccuracyWithReference` 的分工：那个要人写「期望终态」，这个从轨迹里
**自己提取任务与最终结果**，所以不需要金标；代价是「任务」也可能被推断错。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import ToolCall
from sec.evaluation.spans import trace_json
from sec.evaluation.units import render_tools
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.observability.tracing import Span
from sec.prompt import PromptDoc, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.observability.tracing import Span

__all__ = ["TaskCompletion"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

_LEVELS = ["未达成", "部分达成", "基本达成", "完全达成"]


@dataclass
class _TaskOutcome:
    task: str
    outcome: str


@dataclass
class _Verdict:
    verdict: float
    reason: str = ""


class TaskCompletion(Metric):
    """任务完成度：从轨迹提取「任务 + 最终结果」，判结果是否就是任务要的。

    解决什么问题：**用户交代的任务到底完成没**——最贴近「这个 agent 能不能用」。
    它不需要金标：任务与结果都从轨迹（或 input / response / tools）里提取；
    与 `GoalAccuracyWithReference` 相比少了一个人工锚点，但也少了一份标注成本。

    Steps:

    1. 提取任务与结果：有 `trace` 时从轨迹提（1 次调用）；没有就退化成
       `input` + `tools_called` + `response`（1 次调用）；构造参数 `task` 优先覆盖抽出来的任务
    2. 比较「实际结果」与「任务」的吻合程度 → 0~1 + 理由（1 次调用）
    3. `strict_mode=True` 时，`< threshold` 直接归 0

    Usage:

    ```python
    from sec.evaluation import LLMTestCase, ToolCall, evaluate
    from sec.evaluation.metrics import TaskCompletion

    case = LLMTestCase(
        user_input="帮我查一下今天北京的天气，然后提醒我带伞",
        response="北京今天小雨 18℃，已设置 8 点的带伞提醒。",
        tools_called=(
            ToolCall(name="get_weather", args={"city": "北京"}, output="小雨 18℃"),
            ToolCall(name="set_reminder", args={"at": "08:00", "text": "带伞"}, output="已设置"),
        ),
    )

    metric = TaskCompletion(llm_provider=provider)      # 2 次调用
    report = await evaluate([case], [metric])
    result = report.results[0].metrics[0]
    print(result.value, result.traces["task"], result.traces["outcome"])
    ```

    Attributes:

    - `task`：构造时显式给的任务（`None` 表示用抽取结果）
    - `judge`：实际使用的判官——报告里的 `backend` 取自它
    - `trace_prompt` / `workflow_prompt` / `verdict_prompt`：三个提示词
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 有 `trace` | 从轨迹提任务与结果 |
    | 没有 `trace` | 退化成 `user_input` + `tools_called` + `response` |
    | 抽不出任务/结果（或字段为空） | `skipped` |
    | 判定输出不是合法 JSON / `verdict` 越界 | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        task: str | None = None,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "task_completion",
        threshold: float | None = None,
    ) -> None:
        """初始化任务完成度指标。

        Parameters:

        - `llm_provider`：主模型（提取与判定都用它）。`None` → 从 `settings` /
          `current_settings()` 现造
        - `task`：显式指定任务描述；给了就以它为准（不再用抽出来的任务），
          结果抽取照常进行
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`，
          完成度判定改走 `judge.score`（4 档）；提取仍走 LLM
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `name`：报告里的指标名，默认 `"task_completion"`
        - `threshold`：通过阈值，默认 `0.5`
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.task = task
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.trace_prompt = PromptDoc.load("extract_task_and_outcome", base=_PROMPTS)
        self.workflow_prompt = PromptDoc.load("extract_goal_and_outcome", base=_PROMPTS)
        self.verdict_prompt = PromptDoc.load("generate_verdict", base=_PROMPTS)
        self.score_prompt = PromptDoc.load("system_one_score", base=_PROMPTS)

    async def ascore(
        self,
        user_input: str,
        response: str,
        tools_called: tuple[ToolCall, ...] | None = None,
        trace: Span | None = None,
    ) -> MetricResult:
        task, outcome = await self._task_and_outcome(user_input, response, tools_called, trace)
        if not task or not outcome:
            return self._result(
                0.0,
                reason="抽不出任务或最终结果（没有可判的内容）",
                status="skipped",
            )
        verdict, reason = await self._verdict(task, outcome)
        return self._result(
            min(1.0, max(0.0, verdict)),
            reason=reason,
            task=task,
            outcome=outcome,
        )

    async def _task_and_outcome(
        self,
        user_input: str,
        response: str,
        tools_called: tuple[ToolCall, ...] | None,
        trace: Span | None,
    ) -> tuple[str, str]:
        if trace is not None:
            prompt = self.trace_prompt.render(trace=trace_json(trace), output=_TaskOutcome)
        else:
            prompt = self.workflow_prompt.render(
                user_input=user_input,
                tools_called=render_tools(tools_called) or "(无)",
                response=response,
                output=_TaskOutcome,
            )
        raw = await ask(self.llm_provider, prompt)
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"任务/结果抽取输出不是合法 JSON：{str(raw)[:60]!r}")
        parsed = from_dict(_TaskOutcome, data)
        task, outcome = parsed.task.strip(), parsed.outcome.strip()
        # 构造参数优先：给了 task 就用它，但结果仍来自抽取
        if self.task:
            task = self.task.strip()
        return task, outcome

    async def _verdict(self, task: str, outcome: str) -> tuple[float, str]:
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdict_prompt.render(task=task, outcome=outcome, output=_Verdict),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"完成度判定输出不是合法 JSON：{str(raw)[:60]!r}")
            parsed = from_dict(_Verdict, data)
            if not 0.0 <= float(parsed.verdict) <= 1.0:
                raise ValueError(f"verdict 必须在 0~1 之间，收到 {parsed.verdict!r}")
            return float(parsed.verdict), parsed.reason
        position = await self.judge.score(
            {"task": task, "outcome": outcome},
            self.score_prompt.body,
            levels=_LEVELS,
        )
        return min(1.0, max(0.0, position / (len(_LEVELS) - 1))), ""
