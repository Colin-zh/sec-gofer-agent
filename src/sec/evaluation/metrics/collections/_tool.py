"""工具调用数据源：统一从 trace / turns / 列三处取（工具调用组共用）。

为什么需要它：
    ragas 的 `user_input` 是 `AIMessage.tool_calls` 列表——**消息里就有调用**。
    sec 的调用记录可能在三个地方：
      1. 单轮样本列 `tools_called`（`run_eval` 回填的）
      2. 多轮 `turns[*].tools_called`
      3. **trace 里的 tool span**（`kind="tool"`，`attrs["args"]` / `attrs["result"]`）
    指标必须能在三种来源之间退让，否则「有 trace 但没填列」的样本会被判成「一次都没调」——
    那是**静默给 0**，属于契约禁止的失效方式。
"""

from __future__ import annotations

import typing as t

from sec.evaluation.sample import ToolCall, Turn

__all__ = ["tool_calls_from", "tool_calls_from_trace"]

if t.TYPE_CHECKING:
    from sec.observability.tracing import Span


def tool_calls_from_trace(trace: Span | None) -> tuple[ToolCall, ...]:
    """把 trace 里的 tool span 转成 `ToolCall`（按出现顺序）。

    trace 的 tool span 结构（`observability/tracing.py`）：

    ```text
    Span(name=<工具名>, kind="tool", attrs={"args": {...}, "result": "<预览>", ...})
    ```

    `args` 只有开启参数采集时才在；没采集到就给空 dict（**不编造参数**）。
    """
    from sec.evaluation.spans import tool_spans

    calls: list[ToolCall] = []
    for span in tool_spans(trace):
        args = span.attrs.get("args")
        calls.append(
            ToolCall(
                name=span.name,
                args=dict(args) if isinstance(args, dict) else {},
                output=span.attrs.get("result"),
            )
        )
    return tuple(calls)


def tool_calls_from(
    *,
    tools_called: tuple[ToolCall, ...] | None = None,
    turns: tuple[Turn, ...] | None = None,
    trace: Span | None = None,
) -> tuple[ToolCall, ...] | None:
    """按「列 → 轮 → trace」的顺序取实际调用；**三处都没有**返回 `None`（= 无数据）。

    返回 `None` 与返回空元组的区别很重要：
      - `None`：样本压根没记录调用通道 → 调用方记 `skipped`
      - `()`：记录了，但确实一次都没调 → 调用方可判 0 分
    """
    if tools_called is not None:
        return tuple(tools_called)
    if turns is not None:
        return tuple(call for turn in turns for call in (turn.tools_called or ()))
    if trace is not None:
        calls = tool_calls_from_trace(trace)
        return calls if calls else ()
    return None
