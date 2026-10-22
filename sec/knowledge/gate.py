"""基于模型判断本轮是否需要检索工作区知识（KnowledgeGate）。

Gate 失败按 fail-open 处理：检索继续（用原始用户文本作 query），但通过
KnowledgeGateDecision.error 保留失败原因，使调用方能发布可观测的失败事件。
"""

from __future__ import annotations

from dataclasses import dataclass

from sec._types.providers import ModelProvider
from sec.agent._util import complete_text, parse_json_object
from sec.exceptions import ProviderProtocolError, RetryableProviderError

_GATE_SYSTEM = (
    "You decide whether the workspace knowledge base would help answer the "
    "user's current message. Reply with ONLY a JSON object: "
    '{"retrieve": true|false, "query": "short keyword search phrase"}. '
    "Set retrieve to true when the message asks about facts, data, documents, "
    "or database records that may exist in this workspace's configured "
    "knowledge sources (a read-only relational database, or uploaded files). "
    "Set retrieve to false only for self-contained requests that need no "
    "external knowledge (simple greetings, chitchat, or generic how-to "
    "questions needing no reference data). When in doubt, prefer true. The "
    "query must be a short search phrase, not a restatement of the message."
)


@dataclass(frozen=True)
class KnowledgeGateDecision:
    """KnowledgeGate 判断结果；error 非空表示 gate 模型调用失败。"""

    retrieve: bool
    query: str = ""
    error: str | None = None


class KnowledgeGate:
    """用注入的 ModelProvider 判断是否需要检索并提炼 query。"""

    def __init__(self, provider: ModelProvider, *, enabled: bool = True) -> None:
        if not callable(getattr(provider, "complete", None)):
            raise TypeError("gate provider must implement complete()")
        self._provider = provider
        self._enabled = enabled

    async def decide(self, user_text: str) -> KnowledgeGateDecision:
        text = user_text.strip()
        if not self._enabled:
            return KnowledgeGateDecision(retrieve=True, query=text)
        try:
            response = await complete_text(self._provider, _GATE_SYSTEM, text)
        except (RetryableProviderError, ProviderProtocolError) as exc:
            return KnowledgeGateDecision(
                retrieve=True,
                query=text,
                error=f"{type(exc).__name__}: {exc}",
            )
        parsed = parse_json_object(response)
        if parsed is None:
            return KnowledgeGateDecision(
                retrieve=True,
                query=text,
                error="gate returned an unparseable response",
            )
        retrieve = parsed.get("retrieve")
        if not isinstance(retrieve, bool):
            return KnowledgeGateDecision(
                retrieve=True,
                query=text,
                error="gate response missing a boolean retrieve field",
            )
        query = parsed.get("query")
        if not isinstance(query, str):
            query = ""
        return KnowledgeGateDecision(retrieve=retrieve, query=query.strip() or text)
