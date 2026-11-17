"""示例 8：知识库（ingest → retrieve → 版本归档）。

演示：构造 Knowledge → ingest 录入文档（切分 + content_hash 幂等）
→ retrieve 检索知识 → version 版本归档。

运行：uv run python tutorial/demos/08_knowledge.py
embedding 用哈希（演示流程）；生产用 OpenAICompatibleEmbedder。
"""

import asyncio
import hashlib

from sec.cognition import Document, Knowledge
from sec.retrieval import Retriever, RRFFusion, SearchFilters, VectorBranch
from sec.storage import Database
from sec.storage.models import KnowledgeRow
from sec.storage.vector_store import create_vector_store


class HashEmbedder:
    """哈希向量（演示）：文本 → 8 维伪向量。生产换 OpenAICompatibleEmbedder。"""

    async def embed(self, texts):
        return [tuple(hashlib.md5(t.encode()).digest()[i] / 255.0 for i in range(8)) for t in texts]

    async def aclose(self) -> None:
        pass


async def main() -> None:
    db = Database("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    kb = Knowledge(create_vector_store(HashEmbedder(), db, KnowledgeRow), db)

    # ① ingest：录入文档（切分 chunk + 嵌入 + 索引）
    handbook = (
        "发布前需通过 staging 验收。"
        "所有后端服务统一使用 PostgreSQL。"
        "回滚流程：先备份数据库，再切换流量。"
    )
    doc = Document(document_id="handbook", text=handbook, corpus="project-handbook", version="v1")
    n = await kb.ingest(doc, chunk_size=20)
    print(f"① ingest ✓ 切分 {n} 个 chunk")

    # ② content_hash 幂等：重复导入跳过
    n2 = await kb.ingest(doc, chunk_size=20)
    print(f"② 重复导入 ✓ 跳过 {n2} 个（content_hash 幂等）")

    # ③ retrieve：检索知识（统一走检索策略：VectorBranch + RRFFusion，corpus 进召回）
    print("\n=== 检索知识 ===")
    retriever = Retriever(sources=[kb], strategy=RRFFusion(VectorBranch(kb)))
    hits = await retriever.retrieve(
        "发布前要检查什么？", top_k=3, filters=SearchFilters(corpora=("project-handbook",))
    )
    for h in hits:
        print(
            f"  [{h.metadata.get('document_version')}] {h.content[:30]}... "
            f"(doc={h.metadata.get('document_id')}, score={h.score:.3f})"
        )

    # ④ version：版本归档（旧版本失效）
    print("\n=== 版本归档 v1 → v2 ===")
    await kb.version("handbook", "v2", scopes=("public",))
    after = await retriever.retrieve(
        "发布前要检查什么？", top_k=5, filters=SearchFilters(corpora=("project-handbook",))
    )
    print(f"归档后检索：{len(after)} 条（旧版本已失效）")

    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
