"""ToolCorrectness：与金标工具调用序列的匹配度（对齐 deepeval `ToolCorrectnessMetric`）。

解决什么问题：
    「agent 调的工具，和该调的一致吗」。三种匹配模式覆盖不同宽容度：
    逐位全等（最严）、加权 LCS（允许插队但奖励保序）、一对一最大匹配（顺序无关）。
    它比的是**轨迹**，不是结果；给了 `available_tools` 时再叠一层「选择分」。

Steps:
    1. 取实际调用（`tools_called` → `turns[*].tools_called` → trace 里的 tool span）
    2. 按开关选一种匹配算法（见 `Contract`）
    3. 若给了 `available_tools`：额外 1 次调用评「工具选择分」，取 `min(匹配分, 选择分)`

Usage:
    ```python
    metric = ToolCorrectness()
    r = await metric.ascore(
        reference_tool_calls=(ToolCall("search", {"q": "退款"}),),
        tools_called=(ToolCall("search", {"q": "退款"}),),
    )
    assert r.value == 1.0
    ```

Attributes:
    evaluation_params (`tuple[str, ...]`): 比哪些字段，取值 `input_parameters` / `output`。
    should_exact_match (`bool`): 是否要求逐位全等（1/0）。
    should_consider_ordering (`bool`): 是否用加权 LCS（保序但不要求连续）。
    available_tools (`tuple[ToolCall, ...] | None`): 可用工具清单；给了就叠一层选择分。
    name (`str`): 报告中的指标名，默认 `"tool_correctness"`。
    threshold (`float`): 通过阈值，默认 `0.5`。

Contract:
    - **默认（两个开关都关）= 一对一最大匹配**：顺序无关，`score = Σ匹配分 ÷ len(金标)`
    - `should_exact_match=True`：长度必须相等 + 逐位 `name`/`type`（+ 选中字段）全等 → 1 或 0
    - `should_consider_ordering=True`：加权 LCS（DP）`score = 加权长度 ÷ len(金标)`
    - `output` 只有显式写进 `evaluation_params` 才比（上游默认不比）
    - 金标空 / 实际空 → 见下表；两边都空 → `1.0`（上游同）
    - 三个数据源都没有 → `skipped`
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.collections._tool import tool_calls_from
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.evaluation.sample import ToolCall, Turn
from sec.observability.tracing import Span
from sec.prompt import PromptDoc, from_dict, parse_json

__all__ = ["ToolCorrectness"]


@dataclass
class _SelectionOut:
    """上游 `get_tool_selection_score` 的输出（`score` + `reason`）。"""

    score: float = 0.0
    reason: str = ""


_PROMPTS = Path(__file__).parent / "prompts"

#: `evaluation_params` 的合法取值（与上游 `ToolCallParams` 对齐）
PARAMS_INPUT = "input_parameters"
PARAMS_OUTPUT = "output"


class ToolCorrectness(Metric):
    """与金标工具序列匹配（逐位全等 / 加权 LCS / 一对一最大匹配）。

    解决什么问题：
        「该调的调了吗、顺序保住了吗」——可上 CI 的确定性判据。

    Steps:
        1. 取实际调用
        2. 按开关选算法
        3. 可选叠一层 LLM 选择分（取 min）

    Usage:
        ```python
        metric = ToolCorrectness(should_consider_ordering=True)
        result = await metric.ascore(reference_tool_calls=ref, tools_called=pred)
        ```

    Attributes:
        evaluation_params: 比哪些字段（`input_parameters` / `output`）。
        should_exact_match: 逐位全等模式。
        should_consider_ordering: 加权 LCS 模式。
        available_tools: 可选清单（叠选择分）。
        name: 指标名（默认 `"tool_correctness"`）。
        threshold: 通过阈值，默认 `0.5`。

    Contract:
        默认一对一最大匹配；无数据源 `skipped`；不调 LLM（除非给了 `available_tools`）。
    """

    #: 单轮 / 多轮都支持。
    sample_type = None

    def __init__(
        self,
        evaluation_params: tuple[str, ...] = (),
        should_exact_match: bool = False,
        should_consider_ordering: bool = False,
        available_tools: tuple[ToolCall, ...] | None = None,
        llm_provider: t.Any = None,
        name: str = "tool_correctness",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            evaluation_params (`tuple[str, ...]`):
                要比较的字段：`"input_parameters"`（参数）和/或 `"output"`（工具输出）。
                空元组表示只比 `name` + `type`（上游默认）。
            should_exact_match (`bool`):
                `True` 时要求长度相等且逐位全等（得分只能是 0 或 1）。
            should_consider_ordering (`bool`):
                `True` 时用加权 LCS，允许插队/多调但奖励保序。与 `should_exact_match` 互斥。
            available_tools (`tuple[ToolCall, ...] | None`):
                可用工具清单；给了就额外调 1 次模型评「选择分」，最终取 min。
            llm_provider (`ModelProvider | None`):
                判官模型；只有给 `available_tools` 时才用到。
            name (`str`):
                指标名，默认 `"tool_correctness"`。
            threshold (`float | None`):
                通过阈值，默认 `0.5`。

        Raises:
            ValueError: `evaluation_params` 里出现未知字段，或两个模式开关同时打开。
        """
        unknown = sorted(set(evaluation_params) - {PARAMS_INPUT, PARAMS_OUTPUT})
        if unknown:
            raise ValueError(
                f"evaluation_params 只支持 {PARAMS_INPUT} / {PARAMS_OUTPUT}，收到 {unknown}"
            )
        if should_exact_match and should_consider_ordering:
            raise ValueError("should_exact_match 与 should_consider_ordering 互斥，只能选一个")
        self.evaluation_params = tuple(evaluation_params)
        self.should_exact_match = should_exact_match
        self.should_consider_ordering = should_consider_ordering
        self.available_tools = available_tools
        self.llm_provider = llm_provider
        self.selection_prompt = PromptDoc.load("tool_selection", base=_PROMPTS)
        self.name = name
        self._init_threshold(threshold, 0.5)

    # ── 三种匹配算法（上游同名方法）──

    def _tool_match_score(self, expected: ToolCall, called: ToolCall) -> float:
        """同 name + 同 type 时，按 `evaluation_params` 乘出匹配分（0 或 1 的乘积）。"""
        if expected.name != called.name or expected.type != called.type:
            return 0.0
        score = 1.0
        if PARAMS_INPUT in self.evaluation_params:
            score *= self._compare_dicts(expected.args, called.args)
        if PARAMS_OUTPUT in self.evaluation_params and expected.output != called.output:
            score = 0.0
        return score

    @staticmethod
    def _compare_dicts(expected: dict[str, t.Any], called: dict[str, t.Any]) -> float:
        """参数字典比较：键集相等且逐键相等 → 1.0，否则 0.0（上游 `_compare_dicts` 口径）。"""
        return 1.0 if expected == called else 0.0

    def _exact(self, expected: tuple[ToolCall, ...], called: tuple[ToolCall, ...]) -> float:
        if len(called) != len(expected):
            return 0.0
        if not expected:
            return 1.0
        for want, got in zip(expected, called, strict=True):
            if self._tool_match_score(want, got) < 1.0:
                return 0.0
        return 1.0

    def _non_exact(self, expected: tuple[ToolCall, ...], called: tuple[ToolCall, ...]) -> float:
        """贪心一对一最大匹配（顺序无关，每个 called 只能用一次）。"""
        used: set[int] = set()
        total = 0.0
        for want in expected:
            best, best_index = 0.0, None
            for index, got in enumerate(called):
                if index in used:
                    continue
                match = self._tool_match_score(want, got)
                if match > best:
                    best, best_index = match, index
            if best_index is not None:
                used.add(best_index)
                total += best
        return total / len(expected) if expected else 0.0

    def _weighted_lcs(self, expected: tuple[ToolCall, ...], called: tuple[ToolCall, ...]) -> float:
        """加权最长公共子序列 ÷ len(金标)（允许插队/多调，奖励保序）。"""
        if not expected:
            return 0.0
        m, n = len(expected), len(called)
        dp = [[0.0] * (n + 1) for _ in range(m + 1)]
        for i in range(1, m + 1):
            for j in range(1, n + 1):
                match = self._tool_match_score(expected[i - 1], called[j - 1])
                if match <= 0.0:
                    dp[i][j] = max(dp[i - 1][j], dp[i][j - 1])
                else:
                    dp[i][j] = max(dp[i - 1][j], dp[i][j - 1], dp[i - 1][j - 1] + match)
        return dp[m][n] / len(expected)

    def _call_score(self, expected: tuple[ToolCall, ...], called: tuple[ToolCall, ...]) -> float:
        if self.should_exact_match:
            return self._exact(expected, called)
        if self.should_consider_ordering:
            return self._weighted_lcs(expected, called)
        return self._non_exact(expected, called)

    async def _selection_score(self, user_input: str, called: tuple[ToolCall, ...]) -> float:
        """给了 `available_tools` 时评「工具选择分」（1 次调用）。"""
        raw = await ask(
            self.llm_provider,
            self.selection_prompt.render(
                user_input=user_input or "（无）",
                available_tools=", ".join(repr(tool) for tool in self.available_tools or ()),
                tools_called=", ".join(repr(tool) for tool in called),
                output=_SelectionOut,
            ),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"工具选择分输出不是合法 JSON：{str(raw)[:60]!r}")
        out = from_dict(_SelectionOut, data)
        return float(min(1.0, max(0.0, out.score)))

    async def ascore(
        self,
        reference_tool_calls: tuple[ToolCall, ...],
        tools_called: tuple[ToolCall, ...] | None = None,
        turns: tuple[Turn, ...] | None = None,
        trace: Span | None = None,
        user_input: str | None = None,
    ) -> MetricResult:
        called = tool_calls_from(tools_called=tools_called, turns=turns, trace=trace)
        if called is None:
            return self._result(
                0.0,
                reason="样本没有 tools_called / turns / trace，无法判定工具调用",
                status="skipped",
            )
        expected = tuple(reference_tool_calls)
        if not expected and not called:
            return self._result(1.0, reason="没有实调也没有金标调用", call_score=1.0)
        if not expected:
            return self._result(
                0.0,
                reason="金标没有工具调用，但实际调了",
                diagnosis=Diagnosis(category="unexpected_tool_call"),
                call_score=0.0,
            )

        call_score = self._call_score(expected, called)
        score = call_score
        selection: float | None = None
        if self.available_tools:
            selection = await self._selection_score(user_input or "", called)
            score = min(call_score, selection)

        return self._result(
            float(min(1.0, max(0.0, score))),
            reason=""
            if score >= 1.0
            else f"调用匹配分={call_score:.3f}"
            + (f"，选择分={selection:.3f}" if selection is not None else ""),
            diagnosis=None
            if score >= 1.0
            else Diagnosis(
                category="tool_call_mismatch",
                evidence=(
                    f"pred={[c.name for c in called][:5]}",
                    f"ref={[c.name for c in expected][:5]}",
                ),
            ),
            call_score=round(call_score, 4),
            selection_score=None if selection is None else round(selection, 4),
        )
