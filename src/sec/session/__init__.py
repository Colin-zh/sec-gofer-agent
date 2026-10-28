"""session 包 —— 会话与状态机。

管理会话的创建、存储、恢复与执行状态追踪。
"""

from sec.session.session import Session
from sec.session.state import SessionStatus, can_transition

__all__ = ["Session", "SessionStatus", "can_transition"]
