"""会话树（内存对象）。

树节点带 parent_id，active_leaf 指向当前分支叶子。
实时建树：loop 每条消息 append 到树 + 落盘；summary 节点用 firstKeptEntryId 标记保留起点。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from sec.messages.message import (
    AnyMessage,
    AssistantMessage,
    Message,
    SummaryMessage,
    SystemMessage,
    UserMessage,
)
from sec.session.state import PendingApproval, SessionStatus, can_transition
from sec.storage.session_store import SessionEntry, SessionSnapshot, SessionStore
from sec.utils.id import new_id


@dataclass
class Session:
    """一次 Agent 运行的会话树。"""

    id: str
    status: SessionStatus = SessionStatus.IDLE
    version: int = 0
    entries: dict[str, SessionEntry] = field(default_factory=dict)
    active_leaf_id: str | None = None
    pending_approval: tuple[PendingApproval, ...] = ()

    @classmethod
    def from_snapshot(cls, snapshot: SessionSnapshot) -> Session:
        """从存储快照恢复。"""
        return cls(
            id=snapshot.id,
            status=SessionStatus(snapshot.status),
            version=snapshot.version,
            entries={e.id: e for e in snapshot.entries},
            active_leaf_id=snapshot.active_leaf_id,
            pending_approval=snapshot.pending_approval,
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
        entry = SessionEntry(id=new_id(), parent_id=pid, message=message)
        self.entries[entry.id] = entry
        self.active_leaf_id = entry.id
        return entry

    async def append_and_persist(
        self,
        store: SessionStore,
        message: AnyMessage,
        parent_id: str | None = None,
    ) -> SessionEntry:
        """append 到树（内存）+ 落盘，并推进乐观锁版本。

        **唯一入口**：漏更新 `version` 会让下一次 append 撞乐观锁（静默失败）。
        """
        if "sec.turn" in message.metadata:
            raise ValueError("sec.turn metadata is reserved for framework turn boundaries")
        entry = self.append(message, parent_id)
        self.version = await store.append(self.id, self.version, (entry,), self.active_leaf_id)
        return entry

    def append_summary(self, summary: SummaryMessage, first_kept_id: str | None) -> SessionEntry:
        """append summary 节点到末尾（parent=当前 leaf），first_kept_id = 保留起点。"""
        entry = SessionEntry(
            id=new_id(),
            parent_id=self.active_leaf_id,
            message=summary,
            first_kept_id=first_kept_id,
        )
        self.entries[entry.id] = entry
        self.active_leaf_id = entry.id
        return entry

    def start_turn(self, text: str) -> SessionEntry:
        """追加真正任务输入；steering 仍使用 append。"""
        message = replace(Message.user(text), metadata={"sec.turn": {"start": True}})
        return self.append(message)

    def _turn_path(self) -> tuple[list[tuple[SessionEntry, ...]], SessionEntry | None]:
        completed: list[tuple[SessionEntry, ...]] = []
        pending: list[SessionEntry] = []
        for entry in self.collect(stop_at_first_kept=False):
            marker = entry.message.metadata.get("sec.turn")
            if "sec.turn" in entry.message.metadata:
                if not isinstance(marker, dict):
                    raise ValueError(f"invalid turn metadata on entry {entry.id!r}")
                if (
                    set(marker) == {"start"}
                    and marker["start"] is True
                    and isinstance(entry.message, UserMessage)
                ):
                    pending = [entry]
                    continue
                start_id = marker.get("start_entry_id")
                if (
                    not {"start_entry_id"} <= set(marker)
                    or not set(marker) <= {"start_entry_id", "consolidated", "scope"}
                    or ("consolidated" in marker and type(marker["consolidated"]) is not bool)
                    or (
                        "scope" in marker
                        and (not isinstance(marker["scope"], str) or not marker["scope"].strip())
                    )
                    or not isinstance(start_id, str)
                    or not isinstance(entry.message, AssistantMessage)
                    or entry.message.stop_reason != "stop"
                    or entry.message.tool_uses
                    or not pending
                    or pending[0].id != start_id
                ):
                    raise ValueError(f"invalid turn boundary on entry {entry.id!r}")
                pending.append(entry)
                completed.append(
                    tuple(
                        e
                        for e in pending
                        if not isinstance(e.message, (SystemMessage, SummaryMessage))
                    )
                )
                pending = []
            elif pending:
                pending.append(entry)
        return completed, pending[0] if pending else None

    def complete_turns(self) -> tuple[tuple[SessionEntry, ...], ...]:
        """当前原始路径中完整用户 turn 的来源节点，按时间顺序返回。"""
        completed, _ = self._turn_path()
        return tuple(completed)

    def pending_turn_start(self) -> SessionEntry | None:
        """当前路径最后一个尚未完整结束的任务起点。"""
        _, start = self._turn_path()
        return start

    def unconsolidated_turns(self, scope: str) -> tuple[tuple[SessionEntry, ...], ...]:
        if not scope.strip():
            raise ValueError("memory scope must be nonempty")
        pending = []
        for turn in self.complete_turns():
            origin = turn[0].message.metadata.get("sec.procedural_origin")
            procedural = turn[-1].message.metadata.get("sec.procedural")
            if (
                isinstance(origin, dict)
                and origin.get("user_id") is not None
                and origin["user_id"] != scope
            ) or (isinstance(procedural, dict) and procedural.get("scope") != scope):
                raise ValueError("turn procedural user does not match memory scope")
            marker = turn[-1].message.metadata["sec.turn"]
            if "scope" in marker and marker["scope"] != scope:
                raise ValueError("turn memory scope does not match requested user")
            if not marker.get("consolidated", False):
                pending.append(turn)
        return tuple(pending)

    def turn_end_entry(self, start_id: str) -> SessionEntry:
        """准备完整结束标记；调用方持久化成功后再替换内存节点。"""
        start = self.pending_turn_start()
        entry = self.entries.get(self.active_leaf_id or "")
        if start is None or start.id != start_id or entry is None:
            raise ValueError("turn start is not pending on the active path")
        message = entry.message
        if (
            not isinstance(message, AssistantMessage)
            or message.stop_reason != "stop"
            or message.tool_uses
        ):
            raise ValueError("turn end must be a final assistant response")
        if "sec.turn" in message.metadata:
            raise ValueError(f"reserved turn metadata on entry {entry.id!r}")
        metadata = {**message.metadata, "sec.turn": {"start_entry_id": start_id}}
        return replace(entry, message=replace(message, metadata=metadata))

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
