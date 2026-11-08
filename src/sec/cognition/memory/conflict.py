"""冲突管理：检测 + supersedes 解决。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sec.cognition.memory.semantic import MemoryEntry


@dataclass(frozen=True, slots=True)
class ConflictResolution:
    """冲突解决结果。"""

    action: Literal["supersede", "upgrade", "mark_conflict"]
    superseded_id: str | None = None  # 被取代的旧记忆 ID（supersede 时）
    reason: str = ""


class ConflictResolver:
    """冲突检测与解决（独立模块，写入闭环时调用）。"""

    def detect(self, new: MemoryEntry, existing: MemoryEntry) -> bool:
        """冲突 = 同 subject + 同 type，但 content 语义矛盾。

        语义矛盾判断后置（LLM/否定词）；P3-3 先结构化：content 不同即可能冲突。
        """
        if new.subject is None or existing.subject is None:
            return False
        if new.subject != existing.subject or new.type != existing.type:
            return False
        return new.content.strip() != existing.content.strip()

    def resolve(
        self,
        new: MemoryEntry,
        existing_id: str,
        existing: MemoryEntry,
    ) -> ConflictResolution:
        """按策略解决：用户纠正推断 → upgrade；否则 supersede 旧记忆。

        - upgrade：旧是 assistant 推断、新是 user 显式表达 → 用户纠正，不 supersede
        - supersede：默认（用户改口/新信息）→ 旧记忆失效，新记忆记录取代关系
        - mark_conflict：无法判定时标记待确认（后置）
        """
        if existing.source == "assistant" and new.source == "user":
            return ConflictResolution(action="upgrade", reason="用户纠正 agent 推断")
        return ConflictResolution(
            action="supersede",
            superseded_id=existing_id,
            reason="新信息取代旧记忆",
        )
