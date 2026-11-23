"""把多轮会话切成「交互单元」（对齐 deepeval `get_unit_interactions`）。

**为什么需要**：deepeval 的 `GoalAccuracyMetric` 是**逐单元**评分再平均——
一个单元 = 一次用户请求 + 它后面的全部 assistant 动作。逐单元的好处是能回答
「哪一轮搞砸了」，而不是只给整段会话一个分。

切分规则（与 deepeval 一致）：

```text
[user, assistant, assistant, user, assistant]
 └────── 单元 1 ──────┘ └──── 单元 2 ──┘
```

- 边界：当前单元已出现过 user，且「上一条是 assistant、这一条是 user」→ 开新单元
- **连续两条 user 不切**（`user, user, assistant` 属同一单元）
- **末单元必须以 assistant 结尾且长度 > 1**，否则丢掉（没人回复的输入不参与评分）

与 deepeval 的唯一差别：`steps` 里带上**工具返回值**（`ToolCall.output`）——
deepeval 只拼工具名和参数，所以「查了但报错」在它那里看不出来。

退化输入（切不出单元）返回 `()`，由调用方记 `status="skipped"`——**不要静默给 0 分**。
"""

from __future__ import annotations

from dataclasses import dataclass

from sec.evaluation.sample import ToolCall, Turn

__all__ = ["Unit", "render_tools", "unit_interactions"]


@dataclass(frozen=True, slots=True)
class Unit:
    """一个交互单元：用户要什么 + agent 做了哪些动作。"""

    goal: str
    """单元开头**连续**的用户消息（多句合并，换行分隔）。"""

    steps: tuple[str, ...]
    """按时间顺序的动作描述（assistant 消息 + 工具调用与返回值）。"""

    turns: tuple[Turn, ...]
    """原始轮次（指标需要看 role/tools_called 时用）。"""


def render_tools(calls: tuple[ToolCall, ...] | None) -> str:
    """把工具调用渲染成一行行文本：`name(args) -> output`。"""
    if not calls:
        return ""
    lines = []
    for call in calls:
        output = call.output if call.output is not None else "(无返回)"
        lines.append(f"  tool: {call.name}({call.args}) -> {output}")
    return "\n".join(lines)


def unit_interactions(turns: tuple[Turn, ...] | list[Turn]) -> tuple[Unit, ...]:
    """切分交互单元；切不出来返回 `()`。"""
    units: list[tuple[Turn, ...]] = []
    current: list[Turn] = []
    has_user = False

    for turn in turns:
        if current and current[-1].role == "assistant" and turn.role == "user" and has_user:
            units.append(tuple(current))
            current = [turn]
            has_user = True
            continue
        current.append(turn)
        if turn.role == "user":
            has_user = True

    if current and len(current) > 1 and current[-1].role == "assistant" and has_user:
        units.append(tuple(current))

    return tuple(_to_unit(unit) for unit in units)


def _to_unit(turns: tuple[Turn, ...]) -> Unit:
    goal_parts: list[str] = []
    for turn in turns:
        if turn.role != "user":
            break
        goal_parts.append(turn.content or "")

    steps: list[str] = []
    for turn in turns:
        if turn.role != "assistant":
            continue
        if turn.content:
            steps.append(turn.content)
        tools = render_tools(turn.tools_called)
        if tools:
            steps.append(tools)

    return Unit(
        goal="\n".join(part for part in goal_parts if part), steps=tuple(steps), turns=turns
    )
