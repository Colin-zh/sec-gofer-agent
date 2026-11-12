"""session 包 —— 会话与状态机。

管理会话的创建、存储、恢复与执行状态追踪。
"""

from sec.session.session import Session
from sec.session.state import SessionStatus, can_transition
from sec.session.transcript import (
    PREVIEW_CHARS,
    ProcessStep,
    TranscriptMessage,
    clip_preview,
    display_name,
    preview_args,
    preview_of,
    transcript,
)

__all__ = [
    "PREVIEW_CHARS",
    "ProcessStep",
    "Session",
    "SessionStatus",
    "TranscriptMessage",
    "can_transition",
    "clip_preview",
    "display_name",
    "preview_args",
    "preview_of",
    "transcript",
]
