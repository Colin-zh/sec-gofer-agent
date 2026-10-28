"""会话状态机（run 级）。

定义会话生命周期状态 + 合法迁移，对齐 runner 层（非 loop 内部 turn/step）。
"""

from __future__ import annotations

from enum import StrEnum


class SessionStatus(StrEnum):
    """会话状态（run 级）。"""

    IDLE = "idle"  # 初始，run 未开始
    RUNNING = "running"  # run 执行中
    WAITING_INPUT = "waiting_input"  # 审批挂起（policy 后置预留）
    DONE = "done"  # run 正常结束
    FAILED = "failed"  # run 异常
    CANCELLED = "cancelled"  # 外部取消


_ALLOWED: dict[SessionStatus, frozenset[SessionStatus]] = {
    SessionStatus.IDLE: frozenset({SessionStatus.RUNNING, SessionStatus.CANCELLED}),
    SessionStatus.RUNNING: frozenset(
        {
            SessionStatus.DONE,
            SessionStatus.FAILED,
            SessionStatus.CANCELLED,
            SessionStatus.WAITING_INPUT,
        }
    ),
    SessionStatus.WAITING_INPUT: frozenset({SessionStatus.RUNNING, SessionStatus.CANCELLED}),
    SessionStatus.DONE: frozenset({SessionStatus.RUNNING}),  # 续跑（新一轮）
    SessionStatus.FAILED: frozenset({SessionStatus.RUNNING}),  # 重试
    SessionStatus.CANCELLED: frozenset({SessionStatus.RUNNING}),  # 重新开始
}


def can_transition(source: SessionStatus, target: SessionStatus) -> bool:
    """判断 source -> target 是否合法。"""
    return target in _ALLOWED.get(source, frozenset())
