"""记忆整合：从对话提取候选 + 写入闭环（gate 写方向 → conflict → 写入）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession

from sec.cognition.memory.conflict import ConflictResolver
from sec.cognition.memory.gate import MemoryGate
from sec.cognition.memory.semantic import MemoryEntry, SemanticStore, SemanticType
from sec.llm.base import ModelProvider
from sec.llm.calls import CallKind, call_kind
from sec.messages.message import AnyMessage, Message
from sec.prompt import SchemaPrompt, parse_json
from sec.storage.vector_store import Vector

_log = logging.getLogger(__name__)


@dataclass
class ExtractInput:
    """记忆提取输入：user/assistant 对话文本。"""

    conversation: str


@dataclass
class MemoryEntryOut:
    content: str
    #: **用 `Literal` 而不是裸 `str`**：这样生成的 JSON schema 带 `enum`，
    #: 模型不能自由编值（之前模型偶尔返回非 user/assistant 的 source，
    #: 严格解析器直接报错，整轮记忆整理都挂掉）。
    type: Literal["preference", "profile", "fact", "constraint", "goal", "decision", "relationship"]
    source: Literal["user", "assistant"]
    subject: str | None = None  # 关于谁（可选）


@dataclass
class EntriesOut:
    entries: list[MemoryEntryOut]


class MemoryExtractPrompt(SchemaPrompt[ExtractInput, EntriesOut]):
    """记忆提取提示词（结构化 JSON 输出）。"""

    input_model = ExtractInput
    output_model = EntriesOut
    instruction = (
        "你是记忆提取器。从对话中提取可复用、稳定的信息（用户偏好、事实、决策），"
        "只提取明确表达的。content 是自包含的陈述句（不依赖上下文）；"
        "每条 content 只含一个事实/偏好，不合并多主题（原子性）；"
        "subject 是简短名词短语（关于谁）。"
        "忽略问候、闲聊、命令、问题，以及关于记忆或系统状态的陈述；"
        "不提取一次性信息、未验证猜测、模型内部推理，不从未陈述的含义推断。"
        "没有可提取信息时返回空 entries。"
    )
    examples = ()


_EPHEMERAL_MARKERS = (
    "no memory",
    "no relevant",
    "nothing to add",
    "no facts",
    "recall nothing",
)

_VALID_TYPES = {
    "preference",
    "profile",
    "fact",
    "constraint",
    "goal",
    "decision",
    "relationship",
}

#: `source` 常见跑偏写法的归一化（模型有时写 "用户" / "AI" / "助手"）。
_SOURCE_ALIASES = {
    "user": "user",
    "human": "user",
    "用户": "user",
    "本人": "user",
    "assistant": "assistant",
    "ai": "assistant",
    "model": "assistant",
    "助手": "assistant",
    "模型": "assistant",
}


def _normalize_type(raw: object) -> str | None:
    """工具字段归一化：大小写/空白；不属于合法枚举时返回 `None`（跳过该条）。"""
    if not isinstance(raw, str):
        return None
    key = raw.strip().lower()
    return key if key in _VALID_TYPES else None


def _normalize_source(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    return _SOURCE_ALIASES.get(raw.strip().lower())


@dataclass(frozen=True, slots=True)
class ConsolidationEntry:
    """单条候选的处理明细。"""

    content: str  # 候选内容
    action: str  # write / skip / upgrade / supersede
    memory_id: str | None = None  # 写入的新记忆 id
    related_id: str | None = None  # 相关的旧记忆 id（upgrade/supersede 时）
    reason: str = ""


@dataclass(frozen=True, slots=True)
class ConsolidationResult:
    """整合结果（汇总 + 逐条明细）。"""

    extracted: int = 0  # 提取的候选数
    written: int = 0  # 实际写入数
    skipped: int = 0  # 跳过（重复）数
    superseded: int = 0  # 取代旧记忆数
    entries: tuple[ConsolidationEntry, ...] = ()  # 逐条明细


class MemoryConsolidator:
    """写入闭环：提取候选 → gate 写方向 → conflict → 写入。

    Example:
        consolidator = MemoryConsolidator(provider, semantic, gate, conflict)
        result = await consolidator.consolidate([Message.user("我喜欢简短")])
        # result.entries 逐条明细（content/action/memory_id/related_id）
    """

    def __init__(
        self,
        provider: ModelProvider,
        semantic: SemanticStore,
        gate: MemoryGate,
        conflict: ConflictResolver,
    ) -> None:
        self._provider = provider
        self._semantic = semantic
        self._gate = gate
        self._conflict = conflict

    async def prepare(
        self,
        messages: list[AnyMessage],
        *,
        scope: str = "default",
        event_id: str | None = None,
    ) -> tuple[tuple[MemoryEntry, Vector], ...]:
        candidates = await self._extract(messages)
        prepared = []
        for candidate in candidates:
            candidate = replace(candidate, scope=scope, event_id=event_id)
            prepared.append((candidate, await self._semantic.prepare(candidate.content)))
        return tuple(prepared)

    async def consolidate(
        self,
        messages: list[AnyMessage],
        *,
        scope: str = "default",
    ) -> ConsolidationResult:
        """从对话提取候选，经门控/冲突后写入语义记忆。"""
        candidates = [replace(c, scope=scope) for c in await self._extract(messages)]
        return await self._apply(tuple((c, None) for c in candidates))

    async def commit(
        self,
        prepared: tuple[tuple[MemoryEntry, Vector], ...],
        transaction: AsyncSession,
    ) -> ConsolidationResult:
        return await self._apply(prepared, transaction)

    async def _apply(
        self,
        candidates: tuple[tuple[MemoryEntry, Vector | None], ...],
        transaction: AsyncSession | None = None,
    ) -> ConsolidationResult:
        entries: list[ConsolidationEntry] = []
        written = skipped = superseded = 0

        for cand, embedding in candidates:
            related = await self._find_related(cand, embedding, transaction)
            decision = self._gate.evaluate(cand, related)

            if decision.action == "skip":
                skipped += 1
                entries.append(
                    ConsolidationEntry(content=cand.content, action="skip", reason=decision.reason)
                )
                continue
            if decision.action == "write":
                mid = await self._add(cand, embedding, transaction)
                written += 1
                entries.append(
                    ConsolidationEntry(
                        content=cand.content, action="write", memory_id=mid, reason=decision.reason
                    )
                )
                continue

            # update / conflict：冲突解决
            related_id = decision.related_id or ""
            old = next(entry for mid, entry in related if mid == related_id)
            if old.source == "user" and cand.source == "assistant":
                skipped += 1
                entries.append(
                    ConsolidationEntry(
                        content=cand.content,
                        action="skip",
                        related_id=related_id,
                        reason="assistant inference cannot replace an explicit user fact",
                    )
                )
                continue
            resolution = self._conflict.resolve(cand, related_id, old)
            if resolution.action == "upgrade":
                # 用户确认推断：失效旧推断 + 写新显式（source 升级）
                await self._semantic.expire(related_id, transaction)
                mid = await self._add(cand, embedding, transaction)
                written += 1
                entries.append(
                    ConsolidationEntry(
                        content=cand.content,
                        action="upgrade",
                        memory_id=mid,
                        related_id=related_id,
                        reason=resolution.reason,
                    )
                )
            elif resolution.action == "supersede" and resolution.superseded_id:
                await self._semantic.expire(resolution.superseded_id, transaction)
                mid = await self._add(
                    replace(cand, supersedes=(resolution.superseded_id,)),
                    embedding,
                    transaction,
                )
                superseded += 1
                entries.append(
                    ConsolidationEntry(
                        content=cand.content,
                        action="supersede",
                        memory_id=mid,
                        related_id=resolution.superseded_id,
                        reason=resolution.reason,
                    )
                )

        return ConsolidationResult(
            extracted=len(candidates),
            written=written,
            skipped=skipped,
            superseded=superseded,
            entries=tuple(entries),
        )

    async def _add(
        self,
        candidate: MemoryEntry,
        embedding: Vector | None,
        transaction: AsyncSession | None,
    ) -> str:
        if transaction is not None and embedding is not None:
            return await self._semantic.add_prepared(candidate, embedding, transaction)
        return await self._semantic.add(candidate)

    async def _extract(self, messages: list[AnyMessage]) -> list[MemoryEntry]:
        """模型失败或非法结果明确传播，不伪装成空候选。"""
        # **只给 user / assistant 的正文**：`tool_result` 是工具输出，
        # 和「用户的事实/偏好」无关 —— 一次 `grep` 就能把 prompt 塞满
        # 文件列表和词典命中，真正的对话反而被挤掉。
        usable = [m for m in messages if m.role in ("user", "assistant") and (m.text or "").strip()]
        conversation = "\n".join(f"[{m.role}]: {m.text}" for m in usable)
        prompt = MemoryExtractPrompt().to_string(ExtractInput(conversation=conversation))
        with call_kind(CallKind.MEMORY_EXTRACT):
            response = await self._provider.complete([Message.user(prompt)])
        if response.stop_reason != "stop" or response.tool_uses:
            raise ValueError("memory extraction did not complete normally")
        data = parse_json(response.text)
        if data is None:
            raise ValueError("memory extraction has no JSON object")
        return _parse_entries(data)

    async def _find_related(
        self,
        candidate: MemoryEntry,
        embedding: Vector | None = None,
        transaction: AsyncSession | None = None,
    ) -> tuple[tuple[str, MemoryEntry], ...]:
        """找同 subject + 同 type 的已有记忆。"""
        if embedding is not None and transaction is not None:
            hits = await self._semantic.search_prepared(candidate, embedding, transaction)
        else:
            hits = await self._semantic.search_related(
                candidate.content, candidate.type, candidate.scope
            )
        return tuple(
            (h.id, h.entry)
            for h in hits
            if h.entry.subject == candidate.subject
            and (candidate.subject is not None or h.entry.content == candidate.content)
        )


def _parse_entries(data: dict) -> list[MemoryEntry]:
    """严格区分合法空结果和非法提取结果（`data` 已由 `parse_json` 解析）。

    **单条不合法只跳过 + 告警，不整轮失败**：模型偶尔会把 `source` 写成
    "用户" / "AI" 之类（schema 现在已带 `enum`，但非结构化/老模型仍可能跑偏）。
    一条坏 entry 不该让整轮记忆整理挂掉—— 实测表现是 trace 里
    `maintenance · memory` 只是 `status=error`（错误被吞），用户只看到
    「记忆管理出错」却无法自查。
    """
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError("memory extraction entries must be a list")

    result: list[MemoryEntry] = []
    skipped: list[str] = []
    for e in entries:
        if not isinstance(e, dict):
            raise ValueError("memory extraction entry must be an object")
        content = e.get("content")
        if not isinstance(content, str) or not content.strip():
            skipped.append("empty content")
            continue
        if _is_ephemeral(content):
            continue
        typ = _normalize_type(e.get("type"))
        if typ is None:
            skipped.append(f"bad type {e.get('type')!r}")
            continue
        source = _normalize_source(e.get("source"))
        if source is None:
            skipped.append(f"bad source {e.get('source')!r}")
            continue
        raw_subject = e.get("subject")
        if raw_subject is not None and not isinstance(raw_subject, str):
            skipped.append(f"bad subject {raw_subject!r}")
            continue
        result.append(
            MemoryEntry(
                content=content.strip(),
                type=cast(SemanticType, typ),
                source="assistant" if source == "assistant" else "user",
                subject=raw_subject if isinstance(raw_subject, str) and raw_subject else None,
            )
        )
    if skipped:
        _log.warning(
            "memory extraction: 跳过 %d 条不合法 entry（前几条：%s）", len(skipped), skipped[:5]
        )
    return result


def _is_ephemeral(content: str) -> bool:
    """LLM 有时返回「no memory」等空结果标记（而非空 entries），过滤之。"""
    lowered = content.lower()
    return any(marker in lowered for marker in _EPHEMERAL_MARKERS)
