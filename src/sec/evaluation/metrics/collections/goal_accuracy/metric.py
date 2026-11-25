"""GoalAccuracy 三个口径：有金标 / 无金标 / 逐单元合成。

提示词来源：

| 类 | 提示词 | 对齐 |
| --- | --- | --- |
| `GoalAccuracyWithReference` | `infer_goal_outcome.md` + `compare_outcome.md` | ragas |
| `GoalAccuracyWithoutReference` | 同上，比较推断的 `user_goal` | ragas 同名 |
| `GoalAccuracyComposite` | `get_accuracy_score` + `get_plan_evaluation_score` | deepeval 合成 |

`PlanQuality`（只评计划本身）在 `collections/plan_quality/`，与这三个并列——
计划好不好、执行有没有遵循是两件事，`PlanAdherence` 管后者。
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
from sec.evaluation.unit_scoring import Dimension, mean_score, score_units
from sec.evaluation.units import unit_interactions
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = [
    "GoalAccuracyComposite",
    "GoalAccuracyWithReference",
    "GoalAccuracyWithoutReference",
]

_PROMPTS = Path(__file__).resolve().parent / "prompts"

#: Jev 逐单元打分的档位（deepeval `GOAL_ACCURACY_LEVELS`，从低到高）。
_GOAL_LEVELS: tuple[str, ...] = (
    "未达成",
    "微弱尝试",
    "部分达成",
    "基本达成",
    "完全达成",
)

#: deepeval `goal_accuracy.PLAN_QUALITY_LEVELS`——与 `plan_quality` 包里那套
#: （「计划不充分 … 计划出色」）**不是同一套词表**，别混用：这边问的是
#: 「有没有计划、计划清不清晰、有没有被遵循」。
_PLAN_LEVELS: tuple[str, ...] = (
    "没有计划",
    "计划很弱或碎片化，很少被遵循",
    "有部分计划，被部分遵循",
    "计划清晰，多数被遵循",
    "计划完整，完全被遵循",
)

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


class GoalAccuracyWithReference(Metric):
    """目标达成度（**有金标**）：整段会话最后是否达成了 `reference` 描述的**终态**。

    判的是「事办成没」，不是「话写得好不好」：先看整段会话（含工具调用与返回值）
    推断出**实际发生了什么**，再与 `reference` 比语义是否等价。换个等价对象也算达成
    （订了另一家中餐厅、换了个同价位的商品）。

    两种实现（`mode`）：

    | mode | 调用 | 做法 | 限制 |
    | --- | --- | --- | --- |
    | `two_step`（默认，对齐 ragas） | 2 次 | 先推 `end_state`，再比 reference | **只支持 LLM** |
    | `direct` | 1 次 | `judge.noul` 一步判 | 支持 Jev，但没有可审计的 `end_state` |

    两种模式的判定口径**一致**（都要求证据，不认助手自述）；差别只有调用次数与
    能不能审计中间结果。

    解决什么问题：**事情到底办成没**——有「期望终态」时用它，例如「查到北京下雨并把提醒设到 7:30」。
    它看整段会话（含工具返回），所以「助手说办好了、但工具报错」会被判 0；换成等价对象也算达成。

    Steps:

    1.（`two_step`）整段会话（含工具名/参数/返回值）交给模型，推断 `{user_goal, end_state}`；
       `end_state` 只写**已发生的事实**，不采信助手自述（1 次调用）
    2.（`two_step`）`end_state` 与 `reference` 交给比较判官，判语义是否等价
       （换个等价对象也算达成）→ 0/1（1 次调用）
    3.（`direct`）跳过第 1 步：会话 + `reference` 直接交给 `judge.noul` → P(yes)（1 次调用）
    4. 与 `threshold` 比较（二值指标下 `0.5` 等于「必须达成」）

    Usage:

    ```python
    from sec.evaluation import ToolCall, Turn
    from sec.evaluation.metrics import GoalAccuracyWithReference
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    turns = (
        Turn(role="user", content="帮我订今晚 8 点的中餐厅"),
        Turn(
            role="assistant",
            content="已为你订好今晚 8 点，餐厅是中餐厅。",
            tools_called=(
                ToolCall(
                    name="book_table", args={"cuisine": "中餐", "time": "20:00"}, output="已订座"
                ),
            ),
        ),
    )
    reference = "已在中餐厅订到今晚 8 点的位子。"

    metric = GoalAccuracyWithReference(llm_provider=provider)          # two_step，2 次调用
    result = await metric.ascore(turns, reference)
    print(result.value, result.status)          # 1.0 scored
    print(result.traces["end_state"])           # 它认为「实际发生了什么」，可审计

    # 1 次调用（也能切 Jev），但没有可审计的 end_state
    cheap = GoalAccuracyWithReference(llm_provider=provider, mode="direct")
    ```

    Attributes:

    - `mode`：取值 `"two_step"` 或 `"direct"`
    - `judge`：实际使用的判官（`LLMJudge` 或 `JevJudge`）——报告的 `backend` 取自它
    - `workflow_prompt` / `compare_prompt`：两步法用的两个提示词
      （direct 模式不读它们，但仍会加载）
    - `threshold`：通过阈值，默认 `0.5`（二值指标下 = 「必须达成」）

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | `reference` 为空 | `skipped`（以前空 reference 会静默判 1.0） |
    | 模型输出不是合法 JSON | `error` |
    | 真算出 0（没达成） | `scored` |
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
        name: str = "goal_accuracy_with_reference",
        threshold: float | None = None,
    ) -> None:
        """初始化「有金标目标达成度」指标。

        Parameters:

        - `llm_provider`：主模型（`two_step` 的推断与比较都靠它）。`None` → 从
          `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官（`JevClient` 或 `Judge`）。给了它即隐含
          `eval_mode="system_one"`（且只能用 `mode="direct"`）
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `mode`：`"two_step"`（默认，2 次调用、有可审计的 `end_state`）/ `"direct"`
          （1 次调用、可切 Jev）。`two_step` + Jev → 构造期 `ValueError`
        - `name`：报告里的指标名，默认 `"goal_accuracy_with_reference"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`mode` 拼错；或 `mode="two_step"` 却给了 Jev 后端
          （比较步骤用的是 ragas 的自由文本 prompt，Jev 答不了）
        """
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


class GoalAccuracyWithoutReference(Metric):
    """目标达成度（**无金标**）：推断出的「用户目标」↔ 推断出的「实际终态」。

    与 `GoalAccuracyWithReference` 的区别：没有外部锚点，两端都从同一段对话里推出来。
    风险（必须知道）：agent 跑偏时「目标」会跟着跑偏（自证），它测的其实是
    **自洽性**，不是达成度。有金标就优先用 `GoalAccuracyWithReference`。

    与 `WithRef` 一样支持两种 `mode`：

    | mode | 调用 | 做法 | 限制 |
    | --- | --- | --- | --- |
    | `two_step`（默认） | 2 次 | 推目标/终态 → 比两者 | **只支持 LLM** |
    | `direct` | 2 次 | 推目标/终态 → `judge.noul` 一步判 | 支持 Jev；**不省调用** |

    解决什么问题：**没有金标时，「用户要的」和「实际发生的」自洽吗**。
    它是 `GoalAccuracyWithReference` 的降级替代：两端都从同一段对话推断，
    所以测的是自洽性而不是达成度——agent 跑偏时目标会跟着偏（系统性偏高）。

    Steps:

    1. 从会话推断 `user_goal` 与 `end_state`（两端都是推断，1 次调用）
    2.（`two_step`）比较两者语义是否等价 → 0/1（1 次调用）
    3.（`direct`）用 `judge.noul` 一步判等价性（1 次调用，可切 Jev）
    4. 两种 mode 都是 **2 次调用**——推断那一步省不掉

    Usage:

    ```python
    from sec.evaluation import ToolCall, Turn
    from sec.evaluation.metrics import GoalAccuracyWithoutReference
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    turns = (
        Turn(role="user", content="帮我订今晚 8 点的中餐厅"),
        Turn(
            role="assistant",
            content="已为你订好今晚 8 点，餐厅是中餐厅。",
            tools_called=(
                ToolCall(
                    name="book_table", args={"cuisine": "中餐", "time": "20:00"}, output="已订座"
                ),
            ),
        ),
    )

    metric = GoalAccuracyWithoutReference(llm_provider=provider)       # two_step，2 次调用
    result = await metric.ascore(turns)
    print(result.value, result.status)          # 1.0 scored
    print(result.traces["user_goal"], result.traces["end_state"])

    # 切 Jev：只能用 direct（推断那一步仍走 llm_provider），调用次数一样是 2
    direct = GoalAccuracyWithoutReference(llm_provider=provider, mode="direct")
    ```

    Attributes:

    - `mode`：取值 `"two_step"` 或 `"direct"`
    - `judge`：实际使用的判官——报告的 `backend` 取自它
    - `workflow_prompt` / `compare_prompt`：推断与比较用的两个提示词
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 会话里推不出目标/终态（模型输出非法 JSON） | `error` |
    | 真算出 0 | `scored` |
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
        name: str = "goal_accuracy_without_reference",
        threshold: float | None = None,
    ) -> None:
        """初始化「无金标目标达成度」指标。

        Parameters:

        - `llm_provider`：主模型（推断 `user_goal` / `end_state` 必用它，无法用 Jev 代替）。
          `None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `mode`：`"two_step"`（默认，比较走 ragas 的 JSON prompt）/ `"direct"`
          （比较走 yes/no，可切 Jev）。注意两种都是 **2 次调用**——推断那一步省不掉，
          `direct` 的意义是「能换后端」，不是「更便宜」
        - `name`：报告里的指标名，默认 `"goal_accuracy_without_reference"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`mode` 拼错；或 `mode="two_step"` 却给了 Jev 后端
        """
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


class GoalAccuracyComposite(Metric):
    """合成目标达成度：逐单元的「目标 + 计划」两维平均（对齐 deepeval `GoalAccuracyMetric`）。

    解决什么问题：**这一轮到底办成没有，而且办得有条理没有**。不需要金标——
    把多轮会话切成交互单元，每个单元按 5 档分别评 goal 达成度与 plan 质量，
    单元分 = 两者均值，再跨单元平均。（deepeval 是「两维各自跨单元平均、再平均」，
    单元数相同时与逐单元平均等价。）

    与另外两个 `GoalAccuracy*` 的分工：

    | 指标 | 需要金标 | 范围 | 判什么 | 取值 |
    | --- | --- | --- | --- | --- |
    | `GoalAccuracyWithReference` | 是 | 整段会话 | 终态 ↔ reference | 0/1 |
    | `GoalAccuracyWithoutReference` | 否 | 整段会话 | 推断目标 ↔ 推断终态 | 0/1 |
    | `GoalAccuracyComposite` | 否 | 逐单元 | goal + plan 两维 | 0~1 |

    因为多看了「计划质量」，它通常比同一段会话的 `GoalAccuracyWithoutReference` 低——
    **别拿两者的绝对值互相比较**。

    Steps:

    1. 切交互单元（`unit_interactions`）；只保留带用户请求的单元
    2. 每单元两次打分：goal（`get_accuracy_score.md`）与 plan（`get_plan_evaluation_score.md`）；
       Jev 后端时一次 `decide` 同时提交两个维度（省一次请求）
    3. 单元分 = 两维均值 → 跨单元均值；`traces["units"]` 保留两维分与理由

    调用次数 = **2 × 交互单元数**（Jev 后端为 1 × 单元数）。

    与 deepeval 的三处有意差异：

    - `steps_taken` 是**逐条**动作且带**工具返回值**（上游是累积前缀复制、只有工具调用记录）
    - 单元必须含用户请求，以 assistant 开头的单元直接丢弃（上游 `unit_interaction[1:]` 硬跳过首条）
    - 切不出单元 → `skipped`（上游给 0）

    Usage:

    ```python
    from sec.evaluation import ToolCall, Turn
    from sec.evaluation.metrics import GoalAccuracyComposite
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

    metric = GoalAccuracyComposite(llm_provider=provider)   # 2 个单元 → 4 次调用
    result = await metric.ascore(turns)
    print(result.value, result.status)          # 两维平均后跨单元平均，scored
    for unit in result.traces["units"]:
        print(unit["goal"], unit["goal_score"], unit["plan_score"], unit["score"])
    ```

    Attributes:

    - `judge`：实际使用的判官——报告的 `backend` 取自它
    - `goal_prompt` / `plan_prompt`：两个维度的 5 档打分提示词（各 1 次调用/单元）
    - `goal_score_prompt` / `plan_score_prompt`：Jev 后端的判据（对应上游
      `_experimental_system_one_goal_score` / `_experimental_system_one_plan_score`）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 切不出交互单元（没有 user+assistant 成对） | `skipped` |
    | 某个维度打分输出不是合法 JSON | `error` |
    | Jev 少答某个维度 / 档位越界 | `error` |
    """

    sample_type = "multi"

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "goal_accuracy_composite",
        threshold: float | None = None,
    ) -> None:
        """初始化合成目标达成度指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `name`：报告里的指标名，默认 `"goal_accuracy_composite"`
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
        self.goal_prompt = PromptDoc.load("get_accuracy_score", base=_PROMPTS)
        self.plan_prompt = PromptDoc.load("get_plan_evaluation_score", base=_PROMPTS)
        self.goal_score_prompt = PromptDoc.load("system_one_goal_score", base=_PROMPTS)
        self.plan_score_prompt = PromptDoc.load("system_one_plan_score", base=_PROMPTS)
        self._dimensions = (
            Dimension(
                name="goal",
                llm_prompt=lambda unit: self.goal_prompt.render(
                    task=unit.goal, steps_taken="\n".join(unit.steps)
                ),
                judge_instruction=self.goal_score_prompt.body,
                levels=_GOAL_LEVELS,
            ),
            Dimension(
                name="plan",
                llm_prompt=lambda unit: self.plan_prompt.render(
                    task=unit.goal, steps_taken="\n".join(unit.steps)
                ),
                judge_instruction=self.plan_score_prompt.body,
                levels=_PLAN_LEVELS,
            ),
        )

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        units = unit_interactions(turns)
        if not units:
            return self._result(
                0.0,
                reason="没有可评的交互单元（需要 user 请求 + assistant 回复成对出现）",
                status="skipped",
            )
        assert self.llm_provider is not None
        per_unit = await score_units(self.llm_provider, units, self._dimensions, judge=self.judge)
        return self._result(
            mean_score(per_unit),
            reason=f"{len(per_unit)} 个交互单元的平均达成度（goal 与 plan 两维平均）",
            units=[
                {
                    "goal": u.goal,
                    "goal_score": u.scores.get("goal", 0.0),
                    "plan_score": u.scores.get("plan", 0.0),
                    "score": u.score,
                    "goal_reason": u.reasons.get("goal", ""),
                    "plan_reason": u.reasons.get("plan", ""),
                }
                for u in per_unit
            ],
        )
