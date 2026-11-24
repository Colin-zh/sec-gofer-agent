"""PlanQuality：计划质量与遵循度（对齐 deepeval `GoalAccuracyMetric` 的 plan 维度）。

与 `GoalAccuracyByUnit` **并列**，不是它的子项：

| | 问什么 | 明确不看 |
| --- | --- | --- |
| `GoalAccuracyByUnit` | 事情办成了吗 | 过程是否优雅 |
| `PlanQuality` | 计划清不清晰、有没有被遵循 | **正确性**（模板原文：excludes correctness） |

两者会背离——「歪打正着」是达成度高、计划分低；「按流程走但没成」反过来。
合成一个数会把这两种情况糊成同一个分，看不出该修 prompt 还是该修执行能力。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.evaluation.unit_scoring import mean_score, score_units
from sec.evaluation.units import unit_interactions
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["PlanQuality"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


class PlanQuality(Metric):
    """计划质量与遵循度：逐单元评「计划清不清楚 + 有没有按计划走」，跳单元平均。

    问的是**过程**，不是结果：计划是否覆盖了用户要的每一步？执行有没有无理由偏离？
    它**明确不看对错**（deepeval 模板原文：excludes correctness）。

    与 `GoalAccuracyByUnit` 并列，不是它的子项——两者会背离：

    | 情形 | `GoalAccuracyByUnit` | `PlanQuality` |
    | --- | --- | --- |
    | 歪打正着 | 高 | 低 |
    | 按流程走但没成 | 低 | 高 |

    合成一个数会把这两种情况糊成同一个 0.6，看不出该修 prompt 还是该修执行能力。

    调用次数 = **交互单元数**（每个单元一次），与 `GoalAccuracyByUnit` 共用一套切单元。

    解决什么问题：**过程好不好**——计划是否清晰完整、执行有没有无理由偏离；**明确不看结果对错**。
    与 `GoalAccuracyByUnit` 会背离：「歪打正着」是达成高、计划低；「按流程走但没成」反过来。
    合成一个数就看不出该修 prompt 还是该修执行能力。

    Steps:

    1. 切交互单元（与 `GoalAccuracyByUnit` 同一套切法）
    2. 每个单元按 5 档评「计划清晰完整 + 执行是否遵循」，1 次调用/单元
    3. 跨单元取均值；`traces["units"]` 保留逐单元分数与理由

    Usage:

    ```python
    from sec.evaluation import ToolCall, Turn
    from sec.evaluation.metrics import PlanQuality
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    turns = (
        Turn(role="user", content="帮我查一下今天北京的天气"),
        Turn(
            role="assistant",
            content="北京今天小雨 18℃。",
            tools_called=(ToolCall(name="get_weather", args={"city": "北京"}, output="小雨 18℃"),),
        ),
        Turn(role="user", content="再提醒我带伞"),
        Turn(
            role="assistant",
            content="已设置 8 点的带伞提醒。",
            tools_called=(ToolCall(name="set_reminder", args={"at": "08:00"}, output="已设置"),),
        ),
    )

    metric = PlanQuality(llm_provider=provider)             # 2 个单元 → 2 次调用
    result = await metric.ascore(turns)
    print(result.value, result.status)          # 单元均值，scored
    for unit in result.traces["units"]:
        print(unit["goal"], unit["score"], unit["reason"])
    ```

    Attributes:

    - `judge`：实际使用的判官——报告的 `backend` 取自它
    - `plan_prompt`：5 档打分提示词（deepeval `get_plan_evaluation_score` 的中文版）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 切不出交互单元（没有 user+assistant 成对） | `skipped` |
    | 某个单元打分输出不是合法 JSON | `error` |
    """

    sample_type = "multi"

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

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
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
        self.plan_prompt = PromptDoc.load("get_plan_evaluation_score", base=_PROMPTS)

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        units = unit_interactions(turns)
        if not units:
            return self._result(
                0.0,
                reason="没有可评的交互单元（需要 user 请求 + assistant 回复成对出现）",
                status="skipped",
            )
        assert self.llm_provider is not None
        per_unit = await score_units(
            self.llm_provider,
            units,
            lambda unit: self.plan_prompt.render(task=unit.goal, steps_taken="\n".join(unit.steps)),
        )
        return self._result(
            mean_score(per_unit),
            reason=f"{len(per_unit)} 个交互单元的平均计划质量",
            units=[{"goal": u.goal, "score": u.score, "reason": u.reason} for u in per_unit],
        )
