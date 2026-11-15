"""交接信号与控制流类型（runtime 层）。

**为什么住在 runtime 而不是 orchestration**：`loop` / `dispatch` 要读交接结果，
而 runtime 是底层机制、orchestration 是上层能力。类型放这里，方向才是
`orchestration → runtime`。

本模块**零逻辑**：只有数据结构和异常类型。
「怎么生成交接工具」在 [[orchestration/handoff]]。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sec.agent.agent import Agent


__all__ = ["ApprovalSignal", "HandoffRecord", "HandoffRequest", "HandoffSignal"]


@dataclass(frozen=True, slots=True)
class HandoffRecord:
    """一次**已完成**的交接事实：只有名字，可 `asdict()` / `json.dumps()`。

    `RunResult.handoffs` 用的就是它——审计只需要「谁转给了谁、转交说明是什么」，
    不需要目标 Agent 实例（`Agent` 里的 `Tool` 闭包不可序列化）。
    """

    from_agent: str
    to_agent: str
    task: str
    tool_use_id: str = ""

    def __post_init__(self) -> None:
        if not self.from_agent.strip():
            raise ValueError("HandoffRecord.from_agent must be nonempty")
        if not self.to_agent.strip():
            raise ValueError("HandoffRecord.to_agent must be nonempty")


@dataclass(frozen=True, slots=True)
class HandoffRequest:
    """一次**运行中**的交接意图：持有目标 Agent，供 runner 立刻换 agent。

    审计 / 落库用 `to_record()` 转成 `HandoffRecord`。
    """

    target: Agent
    task: str
    from_agent: str
    tool_use_id: str = ""

    def __post_init__(self) -> None:
        if not self.from_agent.strip():
            raise ValueError("HandoffRequest.from_agent must be nonempty")
        if not self.target.name.strip():
            raise ValueError("HandoffRequest.target must have a name")

    @property
    def to_agent(self) -> str:
        return self.target.name

    def to_record(self) -> HandoffRecord:
        return HandoffRecord(
            from_agent=self.from_agent,
            to_agent=self.to_agent,
            task=self.task,
            tool_use_id=self.tool_use_id,
        )


class HandoffSignal(Exception):  # noqa: N818 — 是控制流信号，不是错误
    """交接信号：从工具执行器抛到 ``dispatch_tools``。

    **作用域只有一个函数**：`orchestration/handoff.py` 的 `_HandoffExecutor` 抛，
    `runtime/dispatch.py` 的 `dispatch_tools` 捕。loop / runner 永远看不到它。

    不能复用 `LocalExecutor`——它会 `except Exception` 把信号当成工具错误吞掉。
    """

    def __init__(self, request: HandoffRequest) -> None:
        super().__init__(f"handoff to {request.to_agent}")
        self.request = request


class ApprovalSignal(Exception):  # noqa: N818 — 是控制流信号，不是错误
    """子 run（as_tool）命中 HITL：把子 run 的 pending 上抛给父 run。

    作用域：`orchestration/subagent.py` 的 `delegate` 抛，
    `runtime/dispatch.py` 的 `dispatch_tools` 捕。父 loop / runner 永远看不到它。
    """

    def __init__(
        self,
        sub_session_id: str,
        sub_agent: str,
        pending: tuple[Any, ...],
    ) -> None:
        super().__init__(f"approval pending in subagent {sub_agent}")
        self.sub_session_id = sub_session_id
        self.sub_agent = sub_agent
        self.pending = pending
