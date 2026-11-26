"""MCPPrimitiveUse：MCP 原语选得对不对 + 参数对不对（对齐 deepeval `MCPUseMetric`，单轮）。

解决什么问题：
    MCP 里 agent 能用三类原语：**tools / resources / prompts**。「该读 resource 却去调 tool」
    在普通工具指标里表达不出来，对 MCP 应用却是实打实的选择错误。

Steps:
    1. 一次调用评**原语选择**（连续 0~1，提示词明确「忽略工具是否跑成功」）
    2. 一次调用评**参数正确性**（与各原语 schema 对照）
    3. `score = min(原语分, 参数分)`

Usage:
    ```python
    metric = MCPPrimitiveUse(mcp_servers=(server,), llm_provider=provider)
    r = await metric.ascore(user_input="查订单 A1", mcp_calls=(call,))
    assert 0.0 <= r.value <= 1.0
    ```

Attributes:
    mcp_servers (`tuple[MCPServer, ...]`): 可用原语清单（构造参数，评测时固定）。
    name (`str`): 报告中的指标名，默认 `"mcp_primitive_use"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - **两面取 min**：原语选错或参数错都不通过
    - 没有任何调用 → `skipped`（没东西可判，不是满分）
    - 模型返回的分数越界 → `error`
    - 调用量：2
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.mcp import MCPCall, MCPServer
from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

__all__ = ["MCPPrimitiveUse"]

_PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class _ScoreReason:
    score: float = 0.0
    reason: str = ""


@dataclass
class _In:
    mcp_calls: tuple[MCPCall, ...] = field(default_factory=tuple)
    user_input: str = ""
    actual_output: str = ""


class MCPPrimitiveUse(Metric):
    """MCP 原语选择 + 参数，取 min（deepeval `MCPUseMetric` 口径）。

    解决什么问题：
        「该用 tool 还是 resource/prompt」这类选择错误，普通工具指标根本表达不出来。

    Steps:
        1. 评原语选择（0~1）
        2. 评参数正确性（0~1）
        3. 取 min

    Usage:
        ```python
        metric = MCPPrimitiveUse(mcp_servers=(server,), llm_provider=provider)
        result = await metric.ascore(user_input="查订单", mcp_calls=calls)
        ```

    Attributes:
        mcp_servers: 可用原语清单。
        name: 指标名（默认 `"mcp_primitive_use"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        取 min；无调用 `skipped`；越界 `error`；调用量 2。
    """

    #: 单轮（上游 `BaseMetric`）。
    sample_type = "single"

    def __init__(
        self,
        mcp_servers: tuple[MCPServer, ...] = (),
        llm_provider: t.Any = None,
        *,
        name: str = "mcp_primitive_use",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            mcp_servers (`tuple[MCPServer, ...]`):
                可用原语清单（带 server 归属）；空清单意味着「没有可用原语」。
            llm_provider (`ModelProvider | None`):
                判官模型；`None` 时按 settings 现造。
            name (`str`):
                指标名，默认 `"mcp_primitive_use"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider, kind=CallKind.EVALUATION_JUDGE
        )
        self.mcp_servers = tuple(mcp_servers)
        self.primitive_prompt = PromptDoc.load("primitive_correctness", base=_PROMPTS)
        self.argument_prompt = PromptDoc.load("argument_correctness", base=_PROMPTS)
        self.name = name
        self._init_threshold(threshold, 0.5)

    def _available(self) -> str:
        """把可用原语渲染成文本（带 server 归属）。"""
        blocks = []
        for server in self.mcp_servers:
            blocks.append(
                f"MCP Server {server.name}\n"
                + "\n".join(f"  - {item}" for item in server.primitives)
            )
        return "\n".join(blocks) or "（无）"

    async def _score(self, prompt: PromptDoc, data: _In) -> _ScoreReason:
        raw = await ask(
            self.llm_provider,
            prompt.render(
                user_input=data.user_input or "（无）",
                actual_output=data.actual_output or "（无）",
                available_primitives=self._available(),
                primitives_used=", ".join(str(call) for call in data.mcp_calls) or "（无）",
                output=_ScoreReason,
            ),
        )
        parsed = parse_json(raw)
        if parsed is None:
            raise ValueError(f"{prompt.name} 输出不是合法 JSON：{str(raw)[:60]!r}")
        return from_dict(_ScoreReason, parsed)

    async def ascore(
        self,
        mcp_calls: tuple[MCPCall, ...] | None = None,
        user_input: str | None = None,
        response: str | None = None,
    ) -> MetricResult:
        calls = tuple(mcp_calls or ())
        if not calls:
            return self._result(0.0, reason="没有任何 MCP 原语调用，不适用", status="skipped")
        payload = _In(mcp_calls=calls, user_input=user_input or "", actual_output=response or "")
        primitive = await self._score(self.primitive_prompt, payload)
        argued = await self._score(self.argument_prompt, payload)
        for item in (primitive, argued):
            if not 0.0 <= item.score <= 1.0:
                return self._result(0.0, reason=f"分数越界：{item.score}", status="error")
        score = min(primitive.score, argued.score)
        return self._result(
            float(score),
            reason="\n".join(r for r in (primitive.reason, argued.reason) if r),
            primitive_score=round(primitive.score, 4),
            argument_score=round(argued.score, 4),
        )
