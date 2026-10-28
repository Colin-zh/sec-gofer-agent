"""会话树（内存对象）。

树节点带 parent_id，active_leaf 指向当前分支叶子。
实时建树：loop 每条消息 append 到树 + 落盘；summary 节点用 firstKeptEntryId 标记保留起点。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sec.messages.message import AnyMessage, SummaryMessage, SystemMessage
from sec.session.state import SessionStatus, can_transition
from sec.storage.session_store import SessionEntry, SessionSnapshot


@dataclass
class Session:
    """一次 Agent 运行的会话树。"""

    id: str
    status: SessionStatus = SessionStatus.IDLE
    version: int = 0
    entries: dict[str, SessionEntry] = field(default_factory=dict)
    active_leaf_id: str | None = None

    @classmethod
    def from_snapshot(cls, snapshot: SessionSnapshot) -> Session:
        """从存储快照恢复。"""
        return cls(
            id=snapshot.id,
            status=SessionStatus(snapshot.status),
            version=snapshot.version,
            entries={e.id: e for e in snapshot.entries},
            active_leaf_id=snapshot.active_leaf_id,
        )

    def history(self) -> list[AnyMessage]:
        """给模型：system + summary + 近期（firstKeptEntryId 跳过被摘要旧消息）。"""
        path = self.collect(stop_at_first_kept=True)
        if not any(isinstance(e.message, SummaryMessage) for e in path):
            return [e.message for e in path]
        system = [e.message for e in self.entries.values() if isinstance(e.message, SystemMessage)]
        summaries = [e.message for e in path if isinstance(e.message, SummaryMessage)]
        recent = [e.message for e in path if not isinstance(e.message, SummaryMessage)]
        return system + summaries + recent

    def full_history(self) -> list[AnyMessage]:
        """给客户：完整链剔除 system + summary（真实对话全量）。"""
        path = self.collect(stop_at_first_kept=False)
        return [
            e.message for e in path if not isinstance(e.message, (SystemMessage, SummaryMessage))
        ]

    def collect(self, stop_at_first_kept: bool) -> list[SessionEntry]:
        """从 active_leaf 回溯，返回 root→leaf 顺序。

        stop_at_first_kept=True：遇到 summary 节点时——
        - first_kept_id 非空：回溯到该节点即停（跳过被摘要旧消息）
        - first_kept_id 为空：摘要了所有非 system，只保留 summary（不回溯）。
        """
        if self.active_leaf_id is None:
            return []
        path: list[SessionEntry] = []
        node_id: str | None = self.active_leaf_id
        stop_at: str | None = None
        while node_id is not None:
            entry = self.entries.get(node_id)
            if entry is None:
                break
            if isinstance(entry.message, SummaryMessage) and stop_at_first_kept:
                if entry.first_kept_id is None:
                    path.append(entry)
                    break  # 摘要了所有：只保留 summary
                stop_at = entry.first_kept_id
            path.append(entry)
            if stop_at_first_kept and stop_at is not None and entry.id == stop_at:
                break
            node_id = entry.parent_id
        path.reverse()
        return path

    def append(self, message: AnyMessage, parent_id: str | None = None) -> SessionEntry:
        """沿当前分支（默认 active_leaf）追加一条消息，返回新节点。"""
        pid = parent_id if parent_id is not None else self.active_leaf_id
        entry = SessionEntry(id=uuid.uuid4().hex, parent_id=pid, message=message)
        self.entries[entry.id] = entry
        self.active_leaf_id = entry.id
        return entry

    def append_summary(self, summary: SummaryMessage, first_kept_id: str | None) -> SessionEntry:
        """append summary 节点到末尾（parent=当前 leaf），first_kept_id = 保留起点。"""
        entry = SessionEntry(
            id=uuid.uuid4().hex,
            parent_id=self.active_leaf_id,
            message=summary,
            first_kept_id=first_kept_id,
        )
        self.entries[entry.id] = entry
        self.active_leaf_id = entry.id
        return entry

    def fork(self, parent_id: str) -> None:
        """从历史某点开新分支：active_leaf 切换到 parent_id。"""
        if parent_id not in self.entries:
            raise ValueError(f"unknown entry: {parent_id!r}")
        self.active_leaf_id = parent_id

    def clone(self, new_id: str) -> Session:
        """复制到新会话（entries 复制，active_leaf 不变）。"""
        return Session(
            id=new_id,
            entries=dict(self.entries),
            active_leaf_id=self.active_leaf_id,
        )

    def transition(self, target: SessionStatus) -> None:
        """状态迁移（非法迁移抛 ValueError）。"""
        if not can_transition(self.status, target):
            raise ValueError(f"非法迁移: {self.status} -> {target}")
        self.status = target
