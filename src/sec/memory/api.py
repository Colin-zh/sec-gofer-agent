"""记忆门面：统一入口（组装 gate + retriever + semantic + episodic）。"""

from __future__ import annotations

from sec.llm.base import ModelProvider
from sec.llm.embedding import Embedder
from sec.memory.episodic import EpisodicStore
from sec.memory.gate import MemoryGate
from sec.memory.retriever import MemoryRetrievalResult, MemoryRetriever
from sec.memory.semantic import SemanticStore
from sec.storage.engine import Database
from sec.storage.models import EpisodicRow, SemanticRow
from sec.storage.vector_store import create_vector_store


class Memory:
    """记忆门面（调用方只认这一个对象）。"""

    def __init__(
        self,
        embedder: Embedder,
        db: Database,
        provider: ModelProvider,
        *,
        backend: str = "sqlite",
    ) -> None:
        semantic = SemanticStore(create_vector_store(embedder, db, SemanticRow, backend))
        episodic = EpisodicStore(create_vector_store(embedder, db, EpisodicRow, backend))
        self._gate = MemoryGate(provider)
        self._retriever = MemoryRetriever(semantic, episodic)

    async def retrieve(self, query: str, top_k: int = 5) -> MemoryRetrievalResult:
        """检索记忆：gate 门控 → 并行检索 → 聚合。"""
        decision = await self._gate.decide(query)
        if not decision.retrieve:
            return MemoryRetrievalResult(status="empty")
        return await self._retriever.retrieve(decision.query, top_k)
