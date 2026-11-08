"""记忆门控：LLM 判断要不要检索 + 提炼 query。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from sec.cognition.memory.semantic import MemoryEntry
from sec.llm.base import ModelProvider
from sec.llm.calls import CallKind, call_kind
from sec.messages.message import Message

_GATE_SYSTEM = (
    "你是记忆检索门控。判断用户输入是否需要检索长期记忆。"
    '需要则返回 JSON {"retrieve": true, "query": "提炼的检索词"}；'
    '不需要则返回 {"retrieve": false, "query": ""}。只返回 JSON。'
)

_JSON_RE = re.compile(r"\{[^{}]*\}")


@dataclass(frozen=True, slots=True)
class MemoryGateDecision:
    """读方向门控决策。"""

    retrieve: bool
    query: str


@dataclass(frozen=True, slots=True)
class WriteGateDecision:
    """写方向门控决策（新颖性评估）。"""

    action: Literal["write", "skip", "update", "conflict"]
    reason: str = ""
    related_id: str | None = None  # 相关旧记忆 ID（update/conflict 时）


class MemoryGate:
    """门控：判断要不要检索 + 提炼 query（失败降级为检索，不漏）。"""

    def __init__(self, provider: ModelProvider, *, enabled: bool = True) -> None:
        self._provider = provider
        self._enabled = enabled

    async def decide(self, user_text: str) -> MemoryGateDecision:
        text = user_text.strip()
        if not self._enabled:
            return MemoryGateDecision(retrieve=True, query=text)
        try:
            with call_kind(CallKind.MEMORY_GATE):
                response = await self._provider.complete(
                    [Message.system(_GATE_SYSTEM), Message.user(text)]
                )
        except Exception:
            # 门控失败降级为检索（不漏）
            return MemoryGateDecision(retrieve=True, query=text)
        parsed = _parse(response.text)
        if parsed is None:
            return MemoryGateDecision(retrieve=True, query=text)
        retrieve, query = parsed
        return MemoryGateDecision(retrieve=retrieve, query=query or text)

    def evaluate(
        self,
        candidate: MemoryEntry,
        related: tuple[tuple[str, MemoryEntry], ...] = (),
    ) -> WriteGateDecision:
        """写方向：新颖性评估（结构化，语义矛盾 LLM 后置）。

        related = 同 subject+type 的已有记忆 (id, entry)。
        - 无 related → write（全新）
        - 有 + 内容逐字相同 → skip（重复）
        - 有 + 内容不同 → update（语义矛盾 conflict 后置 LLM）
        """
        if not related:
            return WriteGateDecision(action="write", reason="全新信息")
        best_id, best = related[0]
        if candidate.content.strip() == best.content.strip():
            # 内容相同，但用户显式确认了推断 → update（conflict 会判定 upgrade）
            if best.source == "assistant" and candidate.source == "user":
                return WriteGateDecision(
                    action="update", reason="用户显式确认推断", related_id=best_id
                )
            return WriteGateDecision(action="skip", reason="内容重复")
        return WriteGateDecision(action="update", reason="内容变化", related_id=best_id)


def _parse(text: str) -> tuple[bool, str] | None:
    """从响应里提取 JSON 并解析 {retrieve, query}。"""
    match = _JSON_RE.search(text)
    if match is None:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    retrieve = data.get("retrieve")
    query = data.get("query")
    if not isinstance(retrieve, bool) or not isinstance(query, str):
        return None
    return retrieve, query
