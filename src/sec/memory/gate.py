"""记忆门控：LLM 判断要不要检索 + 提炼 query。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from sec.llm.base import ModelProvider
from sec.messages.message import Message

_GATE_SYSTEM = (
    "你是记忆检索门控。判断用户输入是否需要检索长期记忆。"
    '需要则返回 JSON {"retrieve": true, "query": "提炼的检索词"}；'
    '不需要则返回 {"retrieve": false, "query": ""}。只返回 JSON。'
)

_JSON_RE = re.compile(r"\{[^{}]*\}")


@dataclass(frozen=True, slots=True)
class MemoryGateDecision:
    """门控决策。"""

    retrieve: bool
    query: str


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
