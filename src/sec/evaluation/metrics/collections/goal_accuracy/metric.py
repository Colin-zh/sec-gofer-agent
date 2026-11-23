"""GoalAccuracy 三个口径：有金标 / 无金标 / 逐单元。

提示词来源：

| 类 | 提示词 | 对齐 |
| --- | --- | --- |
| `GoalAccuracyWithRef` | `prompts/infer_goal_outcome.md` + `prompts/compare_outcome.md` | ragas |
| `GoalAccuracyWithoutRef` | 同上，比较 `user_goal` | ragas 同名 |
| `GoalAccuracyByUnit` | `prompts/get_accuracy_score.md` | deepeval 的 goal 维度 |

`PlanQuality`（计划维度）在 `collections/plan_quality/`，与这三个并列——
两个维度会背离（歪打正着 / 按流程走但没成），合成一个数就看不出该修什么。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Literal

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections.goal_accuracy.util import (
    CompareOutcomeInput,
    CompareOutcomeOutput,
    WorkflowInput,
    WorkflowOutput,
)
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.evaluation.unit_scoring import mean_score, score_units
from sec.evaluation.units import unit_interactions
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = [
    "GoalAccuracyByUnit",
    "GoalAccuracyWithRef",
    "GoalAccuracyWithoutRef",
]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

#: `direct` 口径的判定标准（两条路径**必须共用同一个对象**）。
#:
#: 第二条是**证据纪律**：只有助手自述、没有工具返回或明确结果作凭据的，算未达成。
#: 少了它，`direct` 会被 assistant 的自述骗——实测同一段无凭据会话，
#: `two_step` 判 0（它先推出 `end_state="提醒设置未确认"`），`direct` 判 1。
#: 两种模式的差异只应该是「1 次 vs 2 次调用 + 有没有可审计的 end_state」，
#: 不应该是「一个严格、一个宽松」。
_DIRECT_CRITERIA: dict[str, str] = {
    "true": "达成：换个说法、或换成等价的对象也算达成",
    "false": (
        "未达成：只做到一部分、只说了没做、做成了别的事；"
        "只有助手自称、没有工具调用返回或明确结果作凭据的，也算未达成"
    ),
}


def _format_conversation(turns: tuple[Turn, ...]) -> str:
    """`Turn` 列表 → 给 judge 看的纯文本。

    **工具返回值必须进来**：判断「达成没」最硬的证据就是工具返回了什么。
    少了它，「查了但报错」和「查了并成功」在 judge 眼里完全一样（实测过）。
    """
    lines: list[str] = []
    for turn in turns:
        if turn.role == "user":
            lines.append(f"Human: {turn.content}")
            continue
        lines.append(f"AI: {turn.content}")
        for call in turn.tools_called or ():
            output = call.output if call.output is not None else "(无返回)"
            lines.append(f"  tool: {call.name}({call.args}) -> {output}")
    return "\n".join(lines)


async def _infer_goal_outcome(
    provider: ModelProvider,
    prompt: PromptDoc,
    conversation: str,
) -> WorkflowOutput:
    """从对话推断 `{user_goal, end_state}`（解析失败 → 抛错，由 `_score` 记 error）。"""
    raw = await ask(
        provider,
        prompt.render(input_data=WorkflowInput(workflow=conversation), output=WorkflowOutput),
    )
    data = parse_json(raw)
    if data is None:
        raise ValueError(f"模型输出不是合法 JSON：{str(raw)[:60]!r}")
    return from_dict(WorkflowOutput, data)


async def _compare_outcomes(
    provider: ModelProvider,
    prompt: PromptDoc,
    desired: str,
    arrived: str,
) -> tuple[float, str]:
    """ragas 的 compare 步骤：`{reason, verdict}` → `(0/1, reason)`。"""
    raw = await ask(
        provider,
        prompt.render(
            input_data=CompareOutcomeInput(desired_outcome=desired, arrived_outcome=arrived),
            output=CompareOutcomeOutput,
        ),
    )
    data = parse_json(raw)
    if data is None:
        raise ValueError(f"比较输出不是合法 JSON：{str(raw)[:60]!r}")
    out = from_dict(CompareOutcomeOutput, data)
    verdict = 1.0 if str(out.verdict).strip() == "1" else 0.0
    return verdict, out.reason


class GoalAccuracyWithRef(Metric):
    """**有金标**：工作流是否达成了 `reference` 描述的结果。

    两种实现（`mode`）：

    | mode | 调用 | 做法 | 限制 |
    | --- | --- | --- | --- |
    | `two_step`（默认，对齐 ragas） | 2 次 | 先推 `end_state`，再比 reference | **只支持 LLM** |
    | `direct` | 1 次 | `judge.noul` 一步判 | 支持 Jev，但没有可审计的 `end_state` |

    两种模式的判定口径**一致**（都要求证据，不认助手自述）：差别只有调用次数与可审计性。
    """

    sample_type = "multi"
    requires_reference = True

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        mode: Literal["direct", "two_step"] = "two_step",
        name: str = "goal_accuracy_with_ref",
        threshold: float | None = None,
    ) -> None:
        if mode not in ("direct", "two_step"):
            raise ValueError(f"mode 只能是 'direct' 或 'two_step'，收到 {mode!r}")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        if mode == "two_step" and not isinstance(self.judge, LLMJudge):
            # 不许静默降级：two_step 的 compare 用的是 ragas 的自由文本 prompt，Jev 答不了
            raise ValueError(
                "mode='two_step' 只支持 LLM 判官（compare 步骤用 ragas 的文本 prompt）；"
                "要跑 Jev 请用 mode='direct'"
            )
        self.mode = mode
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.workflow_prompt = PromptDoc.load("infer_goal_outcome", base=_PROMPTS)
        self.compare_prompt = PromptDoc.load("compare_outcome", base=_PROMPTS)

    async def ascore(self, turns: tuple[Turn, ...], reference: str) -> MetricResult:
        skipped = self._skip_without_reference(reference)
        if skipped is not None:
            return skipped

        conversation = _format_conversation(turns)
        if self.mode == "direct":
            p = await self.judge.noul(
                {"conversation": conversation, "reference": reference},
                "工作流是否达成了这个期望结果？",
                criteria=_DIRECT_CRITERIA,
            )
            return self._result(min(1.0, max(0.0, p)), mode=self.mode)

        assert self.llm_provider is not None
        inferred = await _infer_goal_outcome(self.llm_provider, self.workflow_prompt, conversation)
        verdict, reason = await _compare_outcomes(
            self.llm_provider, self.compare_prompt, reference, inferred.end_state
        )
        return self._result(
            verdict,
            reason=reason,
            mode=self.mode,
            end_state=inferred.end_state,
            inferred_user_goal=inferred.user_goal,
        )


class GoalAccuracyWithoutRef(Metric):
    """**无金标**：推断的「用户目标」↔ 推断的「实际终态」。

    风险（必须知道）：两端都来自同一段对话，agent 跑偏时目标会跟着偏——
    它测的其实是**自洽性**，不是达成度。要外部锚点请用 `WithReference`。
    """

    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        mode: Literal["direct", "two_step"] = "two_step",
        name: str = "goal_accuracy_without_ref",
        threshold: float | None = None,
    ) -> None:
        if mode not in ("direct", "two_step"):
            raise ValueError(f"mode 只能是 'direct' 或 'two_step'，收到 {mode!r}")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        if mode == "two_step" and not isinstance(self.judge, LLMJudge):
            raise ValueError(
                "mode='two_step' 只支持 LLM 判官（compare 步骤用 ragas 的文本 prompt）；"
                "要跑 Jev 请用 mode='direct'"
            )
        self.mode = mode
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.workflow_prompt = PromptDoc.load("infer_goal_outcome", base=_PROMPTS)
        self.compare_prompt = PromptDoc.load("compare_outcome", base=_PROMPTS)

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        conversation = _format_conversation(turns)
        assert self.llm_provider is not None
        inferred = await _infer_goal_outcome(self.llm_provider, self.workflow_prompt, conversation)

        if self.mode == "direct":
            p = await self.judge.noul(
                {"desired_outcome": inferred.user_goal, "arrived_outcome": inferred.end_state},
                "实际达成的状态是否满足了推断出的用户目标？",
                criteria=_DIRECT_CRITERIA,
            )
            verdict, reason = min(1.0, max(0.0, p)), ""
        else:
            verdict, reason = await _compare_outcomes(
                self.llm_provider, self.compare_prompt, inferred.user_goal, inferred.end_state
            )

        return self._result(
            verdict,
            reason=reason,
            mode=self.mode,
            user_goal=inferred.user_goal,
            end_state=inferred.end_state,
        )


class GoalAccuracyByUnit(Metric):
    """**逐单元达成度**（对齐 deepeval `GoalAccuracyMetric` 的 goal 维度）。

    切交互单元 → 每单元按 `prompts/get_accuracy_score.md` 打 5 档 → 跨单元平均。
    与 `WithReference` 的区别：不需要金标，但**能定位到哪一轮没达成**。
    """

    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "goal_accuracy_by_unit",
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
        self._init_threshold(threshold, 0.5)
        self.accuracy_prompt = PromptDoc.load("get_accuracy_score", base=_PROMPTS)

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
            lambda unit: self.accuracy_prompt.render(
                task=unit.goal, steps_taken="\n".join(unit.steps)
            ),
        )
        return self._result(
            mean_score(per_unit),
            reason=f"{len(per_unit)} 个交互单元的平均达成度",
            units=[{"goal": u.goal, "score": u.score, "reason": u.reason} for u in per_unit],
        )
