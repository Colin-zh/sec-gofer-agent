"""MCPTaskCompletion：用户**看得见**的任务完成度（对齐 deepeval `MCPTaskCompletionMetric`）。

解决什么问题：
    MCP 应用里工具跑成功 ≠ 任务完成。**用户只看得到助手说的话**：
    「退款成功」这句话没出现，用户就不知道退款成没成。所以判据必须是**可见证据**。

Steps:
    1. 按 `user→assistant` 单元切 task，把单元内的 MCP 交互与可见回复拼成 `steps_taken`
    2. 每个 task 一次调用打 `score ∈ [0,1]`（允许 0.25/0.5/0.75 表达部分完成）
    3. `score = mean(task 分)`

Usage:
    ```python
    metric = MCPTaskCompletion(llm_provider=provider)
    r = await metric.ascore(turns=turns)
    assert 0.0 <= r.value <= 1.0
    ```

Attributes:
    name (`str`): 报告中的指标名，默认 `"mcp_task_completion"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - **平均，不是 min**（与 `MCPPrimitiveUse` 不同：这里问「总体办成多少」）
    - 提示词硬规则：**内部工具调用/输出不得影响分数**，除非它体现在可见回复里
    - 没有完整单元 → `skipped`；分数越界 → `error`
    - 调用量：N task + 1（final reason）
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.evaluation.units import unit_interactions
from sec.llm.calls import CallKind
from sec.llm.judge import judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

__all__ = ["MCPTaskCompletion"]

_PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class _ScoreReason:
    score: float = 0.0
    reason: str = ""


@dataclass
class _Reason:
    reason: str = ""


@dataclass
class _Task:
    task: str = ""
    steps: tuple[str, ...] = field(default_factory=tuple)


class MCPTaskCompletion(Metric):
    """用户可见的任务完成度（逐 task 平均）。

    解决什么问题：
        「agent 说清楚了没办成、办成了有没有告诉用户」。

    Steps:
        1. 切 task（user→assistant 单元）
        2. 逐 task 打 0~1
        3. 平均

    Usage:
        ```python
        metric = MCPTaskCompletion(llm_provider=provider)
        result = await metric.ascore(turns=case.turns)
        ```

    Attributes:
        name: 指标名（默认 `"mcp_task_completion"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        平均；无单元 `skipped`；越界 `error`；调用量 N+1。
    """

    #: 多轮（上游 `BaseConversationalMetric`）。
    sample_type = "multi"

    def __init__(
        self,
        llm_provider: t.Any = None,
        *,
        include_reason: bool = True,
        name: str = "mcp_task_completion",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            llm_provider (`ModelProvider | None`):
                判官模型；`None` 时按 settings 现造。
            include_reason (`bool`):
                是否额外 1 次调用写最终说明，默认 `True`。
            name (`str`):
                指标名，默认 `"mcp_task_completion"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider, kind=CallKind.EVALUATION_JUDGE
        )
        self.include_reason = include_reason
        self.task_prompt = PromptDoc.load("task_completion", base=_PROMPTS)
        self.reason_prompt = PromptDoc.load("final_reason", base=_PROMPTS)
        self.name = name
        self._init_threshold(threshold, 0.5)

    def _tasks(self, turns: tuple[Turn, ...]) -> list[_Task]:
        out: list[_Task] = []
        for unit in unit_interactions(turns):
            steps: list[str] = []
            for turn in unit.turns:
                if turn.role != "assistant":
                    continue
                if turn.content:
                    steps.append(f"agent 对用户的回复：{turn.content}")
                for call in turn.tools_called or ():
                    steps.append(f"工具调用：{call.name}({call.args}) -> {call.output}")
            out.append(_Task(task=unit.goal, steps=tuple(steps)))
        return out

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        tasks = self._tasks(tuple(turns))
        if not tasks:
            return self._result(
                0.0, reason="没有完整的 user→assistant 单元，无法判定", status="skipped"
            )

        scores: list[float] = []
        reasons: list[str] = []
        for task in tasks:
            raw = await ask(
                self.llm_provider,
                self.task_prompt.render(
                    task=task.task,
                    steps_taken="\n".join(task.steps) or "（无）",
                    output=_ScoreReason,
                ),
            )
            data = parse_json(raw)
            if data is None:
                return self._result(
                    0.0, reason=f"任务完成度输出不是合法 JSON：{str(raw)[:60]!r}", status="error"
                )
            out = from_dict(_ScoreReason, data)
            if not 0.0 <= out.score <= 1.0:
                return self._result(0.0, reason=f"分数越界：{out.score}", status="error")
            scores.append(out.score)
            reasons.append(out.reason)

        score = sum(scores) / len(scores)
        reason = ""
        if self.include_reason:
            raw = await ask(
                self.llm_provider,
                self.reason_prompt.render(
                    final_score=round(score, 4),
                    success=score >= self.threshold,
                    reasons="\n".join(r for r in reasons if r) or "（无）",
                    output=_Reason,
                ),
            )
            data = parse_json(raw)
            if data is not None:
                reason = from_dict(_Reason, data).reason.strip()
        return self._result(
            float(score),
            reason=reason,
            tasks=len(tasks),
            task_scores=[round(s, 4) for s in scores],
        )
