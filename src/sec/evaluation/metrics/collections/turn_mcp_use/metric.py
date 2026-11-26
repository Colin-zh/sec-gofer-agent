"""TurnMCPUse：多轮的 MCP 原语使用质量（对齐 deepeval `MultiTurnMCPUseMetric`）。

解决什么问题：
    `MCPPrimitiveUse` 只看单轮；真实 agent 会**跨多轮**累积原语使用（这轮查 resource、
    下轮调 tool 写回）。要判「整段会话里原语用得对不对」得逐轮收集再汇总。

Steps:
    1. 按 `user→assistant` 单元切 task
    2. 每个 task 一次调用评**原语选择**、一次调用评**参数正确性**（4 档 → 百分比）
    3. `score = min(mean(选择), mean(参数))`

Usage:
    ```python
    metric = TurnMCPUse(mcp_servers=(server,), llm_provider=provider)
    r = await metric.ascore(turns=turns)
    ```

Attributes:
    mcp_servers (`tuple[MCPServer, ...]`): 可用原语清单。
    name (`str`): 报告中的指标名，默认 `"turn_mcp_use"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - **两面取 min**（与 `MCPTaskCompletion` 的 mean 不同）
    - 无完整单元 → `skipped`；越界 → `error`
    - 调用量：2×task（+ 1 final reason 预留）
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from pathlib import Path

from sec.evaluation.mcp import MCPServer
from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.sample import Turn
from sec.evaluation.units import unit_interactions
from sec.llm.calls import CallKind
from sec.llm.judge import judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

__all__ = ["TurnMCPUse"]

_PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class _ScoreReason:
    score: float = 0.0
    reason: str = ""


@dataclass
class _In:
    task: str = ""
    available_tools: str = ""
    steps_taken: str = ""
    available_resources: str = ""
    available_prompts: str = ""


class TurnMCPUse(Metric):
    """多轮 MCP 原语选择 + 参数，取 min（deepeval `MultiTurnMCPUseMetric` 口径）。

    解决什么问题：
        「整段会话里原语用得对不对」——逐轮评，再汇总。

    Steps:
        1. 切 task
        2. 每 task 评选择 + 参数
        3. 两个均分取 min

    Usage:
        ```python
        metric = TurnMCPUse(mcp_servers=(server,), llm_provider=provider)
        result = await metric.ascore(turns=case.turns)
        ```

    Attributes:
        mcp_servers: 可用原语清单。
        name: 指标名（默认 `"turn_mcp_use"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        取 min；无单元 `skipped`；越界 `error`。
    """

    #: 多轮。
    sample_type = "multi"

    def __init__(
        self,
        mcp_servers: tuple[MCPServer, ...] = (),
        llm_provider: t.Any = None,
        *,
        name: str = "turn_mcp_use",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            mcp_servers (`tuple[MCPServer, ...]`):
                可用原语清单（带 server 归属）。
            llm_provider (`ModelProvider | None`):
                判官模型；`None` 时按 settings 现造。
            name (`str`):
                指标名，默认 `"turn_mcp_use"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider, kind=CallKind.EVALUATION_JUDGE
        )
        self.mcp_servers = tuple(mcp_servers)
        self.tool_prompt = PromptDoc.load("tool_correctness", base=_PROMPTS)
        self.args_prompt = PromptDoc.load("args_correctness", base=_PROMPTS)
        self.name = name
        self._init_threshold(threshold, 0.5)

    def _primitives(self, kind: str) -> str:
        blocks: list[str] = []
        for server in self.mcp_servers:
            items = [str(item) for item in server.primitives if str(item.kind) == kind]
            if items:
                blocks.append(f"MCP Server {server.name}\n" + "\n".join(f"  - {i}" for i in items))
        return "\n".join(blocks) or "（无）"

    async def _score(self, prompt: PromptDoc, payload: _In) -> _ScoreReason:
        raw = await ask(
            self.llm_provider,
            prompt.render(
                task=payload.task or "（无）",
                available_tools=payload.available_tools or "（无）",
                available_resources=payload.available_resources or "（无）",
                available_prompts=payload.available_prompts or "（无）",
                steps_taken=payload.steps_taken or "（无）",
                output=_ScoreReason,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"{prompt.name} 输出不是合法 JSON：{str(raw)[:60]!r}")
        return from_dict(_ScoreReason, data)

    async def ascore(self, turns: tuple[Turn, ...]) -> MetricResult:
        units = unit_interactions(tuple(turns))
        if not units:
            return self._result(
                0.0, reason="没有完整的 user→assistant 单元，无法判定", status="skipped"
            )

        tool_scores: list[float] = []
        args_scores: list[float] = []
        for unit in units:
            steps = [
                f"工具调用：{call.name}({call.args}) -> {call.output}"
                for turn in unit.turns
                for call in (turn.tools_called or ())
            ] or [f"agent 回复：{turn.content}" for turn in unit.turns if turn.role == "assistant"]
            payload = _In(
                task=unit.goal,
                available_tools=self._primitives("tool"),
                available_resources=self._primitives("resource"),
                available_prompts=self._primitives("prompt"),
                steps_taken="\n".join(steps),
            )
            tool_score = await self._score(self.tool_prompt, payload)
            args_score = await self._score(self.args_prompt, payload)
            for item in (tool_score, args_score):
                if not 0.0 <= item.score <= 1.0:
                    return self._result(0.0, reason=f"分数越界：{item.score}", status="error")
            tool_scores.append(tool_score.score)
            args_scores.append(args_score.score)

        tool_mean = sum(tool_scores) / len(tool_scores)
        args_mean = sum(args_scores) / len(args_scores)
        return self._result(
            float(min(tool_mean, args_mean)),
            tasks=len(units),
            tool_mean=round(tool_mean, 4),
            args_mean=round(args_mean, 4),
        )
