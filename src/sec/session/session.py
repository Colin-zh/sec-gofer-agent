"""会话树（内存对象）。

树节点带 parent_id，active_leaf 指向当前分支叶子。
持久化委托 SessionStore（load / append 批次）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sec.messages.message import AnyMessage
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
        """active_leaf 回溯到根，返回给模型的消息序列。"""
        if self.active_leaf_id is None:
            return []
        path: list[AnyMessage] = []
        node_id: str | None = self.active_leaf_id
        while node_id is not None:
            entry = self.entries.get(node_id)
            if entry is None:
                break
            path.append(entry.message)
            node_id = entry.parent_id
        return list(reversed(path))

    def append(self, message: AnyMessage, parent_id: str | None = None) -> SessionEntry:
        """沿当前分支（默认 active_leaf）追加一条消息，返回新节点。"""
        pid = parent_id if parent_id is not None else self.active_leaf_id
        entry = SessionEntry(id=uuid.uuid4().hex, parent_id=pid, message=message)
        self.entries[entry.id] = entry
        self.active_leaf_id = entry.id
        return entry

    def append_many(self, messages: list[AnyMessage]) -> list[SessionEntry]:
        """沿当前分支批量追加消息，节点串成链，返回新节点。"""
        entries: list[SessionEntry] = []
        parent = self.active_leaf_id
        for m in messages:
            entry = SessionEntry(id=uuid.uuid4().hex, parent_id=parent, message=m)
            self.entries[entry.id] = entry
            parent = entry.id
            entries.append(entry)
        if entries:
            self.active_leaf_id = entries[-1].id
        return entries

    def transition(self, target: SessionStatus) -> None:
        """状态迁移（非法迁移抛 ValueError）。"""
        if not can_transition(self.status, target):
            raise ValueError(f"非法迁移: {self.status} -> {target}")
        self.status = target
