"""示例 9：检索评估 —— 单路向量 vs 三路 RRF（Recall@k / MRR / nDCG）。

演示：构造固定语料 + 查询集，对比 `Retriever.vector`（单路向量）与
`Retriever.hybrid`（BM25 + 向量 + 时间 → RRF）的检索质量。

运行：uv run python tutorial/demos/09_retrieval_eval.py
注：embedding 用哈希（无语义），重点展示 BM25（精确词）与时间（最近）对向量的互补；
真实语义评估用 OpenAICompatibleEmbedder。
"""

import asyncio
import hashlib
import math

from sec.cognition.memory.api import Memory
from sec.cognition.memory.episodic import EpisodicRecord
from sec.cognition.memory.semantic import MemoryEntry
from sec.messages.message import Message
from sec.retrieval import Retriever, SearchFilters
from sec.storage.engine import Database


class HashEmbedder:
    """哈希向量（演示）：无语义，用于展示 BM25/时间的互补。"""

    async def embed(self, texts):
        return [tuple(hashlib.md5(t.encode()).digest()[i] / 255.0 for i in range(8)) for t in texts]

    async def aclose(self) -> None:
        pass


class AllowProvider:
    """假 provider：门控永远说「检索」，其余调用不参与。"""

    async def complete(self, messages, tools=(), options=None, *, on_call=None):
        return Message.assistant('{"retrieve": true, "query": "task"}')

    def stream(self, messages, tools=(), options=None, *, on_call=None):
        raise NotImplementedError  # gate 只用 complete

    async def aclose(self) -> None:
        pass


def recall_at_k(hits, relevant, k: int = 3) -> float:
    got = {h.id for h in hits[:k]} & set(relevant)
    return len(got) / len(relevant) if relevant else 0.0


def mrr(hits, relevant) -> float:
    for i, h in enumerate(hits, 1):
        if h.id in relevant:
            return 1.0 / i
    return 0.0


def ndcg_at_k(hits, relevant, k: int = 3) -> float:
    dcg = sum(1.0 / math.log2(i + 2) for i, h in enumerate(hits[:k]) if h.id in relevant)
    ideal = sum(1.0 / math.log2(i + 2) for i in range(min(len(relevant), k)))
    return dcg / ideal if ideal else 0.0


async def main() -> None:
    db = Database("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    memory = Memory(HashEmbedder(), db, AllowProvider())

    # ① 固定语料
    m1 = await memory._semantic.add(
        MemoryEntry(content="Alice 喜欢 Python", type="preference", source="user", scope="alice")
    )
    m2 = await memory._semantic.add(
        MemoryEntry(content="Alice 是 VIP 客户", type="profile", source="user", scope="alice")
    )
    e1 = await memory._episodic.add(
        EpisodicRecord("s1", "e1", "Alice 昨天问过退款流程", "message", scope="alice")
    )
    e2 = await memory._episodic.add(
        EpisodicRecord("s1", "e2", "Alice 上周咨询产品 A", "message", scope="alice")
    )
    # 干扰语料：20 条无关语义（不含 VIP/Python/退款等关键词），让 top_k 竞争更激烈
    for i in range(20):
        await memory._semantic.add(
            MemoryEntry(
                content=f"Alice 喜欢颜色 {i}", type="preference", source="user", scope="alice"
            )
        )
    print(f"① 语料：m1={m1[:8]} m2={m2[:8]} e1={e1[:8]} e2={e2[:8]} + 20 条干扰")

    # ② 固定查询集（query → 相关 doc）
    queries = [
        ("VIP", {m2}),  # 关键词：精确词匹配（BM25 强，hash 向量随机）
        ("最近聊了什么", {e1}),  # 时间：最近优先（时间强）
        ("Alice 用什么语言", {m1}),  # 语义：同义（真实 embedding 强，hash 弱）
    ]

    # ③ 对比 vector vs hybrid
    vector = Retriever.vector([memory._semantic, memory._episodic])
    hybrid = memory._retriever  # Memory 默认 hybrid

    print("\n②③ 对比（top_k=3）")
    print(f"{'查询':<18} {'策略':<8} {'Recall@3':<10} {'MRR':<8} {'nDCG@3':<8}")
    for query, relevant in queries:
        filters = SearchFilters(scopes=("alice",))
        for name, retriever in (("vector", vector), ("hybrid", hybrid)):
            hits = await retriever.retrieve(query, top_k=3, filters=filters)
            r = recall_at_k(hits, relevant)
            m = mrr(hits, relevant)
            n = ndcg_at_k(hits, relevant)
            print(f"{query:<18} {name:<8} {r:<10.3f} {m:<8.3f} {n:<8.3f}")
        print()

    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
