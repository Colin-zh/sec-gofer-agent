"""第 6 课：知识库（Knowledge + corpora）。

跑法：uv run python tutorial/06-knowledge.py

需要 .env 里配好 EMBEDDING_*。
"""

import asyncio

from sec import Agent, Settings
from sec.cognition import Cognition, Document, Knowledge, Memory
from sec.llm import OpenAICompatibleEmbedder, OpenAIProvider
from sec.storage import Database
from sec.storage.models import KnowledgeRow
from sec.storage.vector_store import create_vector_store


async def main() -> None:
    settings = Settings.from_env(log_level="WARNING")
    # 存储直接用 .env 的 SEC_DATABASE_URL（PostgreSQL）；没配就退回内存 SQLite。
    # 检索后端（pgvector / FTS5）由 Database 按 URL 自动推断，不用手写。
    db_url = settings.database_url or "sqlite+aiosqlite:///:memory:"
    provider = OpenAIProvider(
        api_key=settings.openai_api_key or "",
        model=settings.openai_model,
        base_url=settings.openai_base_url,
    )
    embedder = OpenAICompatibleEmbedder.from_settings(settings)

    db = Database(db_url)
    await db.create_tables()

    # ① 知识库：独立构造
    kb = Knowledge(create_vector_store(embedder, db, KnowledgeRow), db)

    # ② 灌入两份文档，分属两个语料库
    await kb.ingest(
        Document(
            document_id="handbook",
            text="发布前必须过 CI。禁止裸 except。公共函数必须有 docstring。",
            corpus="handbook",
            scope="public",  # ← 所有人可读
        )
    )
    await kb.ingest(
        Document(
            document_id="contract",
            text="本合同有效期为一年，续签需提前 30 天通知。",
            corpus="legal",
            scope="alice",  # ← 只有 alice 可读
        )
    )
    print("① 灌入 2 份文档")

    # ③ 交给 Memory（知识只是检索源之一）
    # 门面：事实记忆 + 知识库（Memory 本身不认识 Knowledge）
    cognition = Cognition(memory=Memory(embedder, db, provider), knowledge=kb)
    memory = cognition

    # ④ 只查 handbook 语料库
    #    use_gate=False：跳过 LLM 门控（教程要确定性；生产一般开着）
    bundle = await memory.retrieve(
        "发布前要做什么",
        top_k=3,
        scopes=("alice",),
        corpora=("handbook",),  # ← 限定语料库
        use_gate=False,
    )
    print("\n② 查 handbook：")
    for ref in bundle.knowledge:
        print(f"  {ref.content}")

    # ⑤ 查两个语料库（alice 能看到自己的合同）
    bundle2 = await memory.retrieve(
        "有效期多久",
        top_k=3,
        scopes=("alice",),
        corpora=("handbook", "legal"),
        use_gate=False,
    )
    print("\n③ 查 handbook + legal：")
    for ref in bundle2.knowledge:
        print(f"  {ref.content}")

    # ⑥ bob 查不到 alice 的合同（scope 隔离）
    bob = await memory.retrieve(
        "有效期多久",
        top_k=3,
        scopes=("bob",),
        corpora=("handbook", "legal"),
        use_gate=False,
    )
    leaked = [r.content for r in bob.knowledge if "合同" in r.content]
    print(f"\n④ bob 查：{len(bob.knowledge)} 条，其中合同内容 {len(leaked)} 条（应为 0）")

    # ⑦ Agent 用知识库答题
    agent = Agent(
        name="assistant",
        instructions=(
            "只能根据提供的知识证据回答。证据里没有的信息就说不知道，不要用你自己的知识补充。"
        ),
    )
    result = await agent.run(
        "发布前必须做什么？",
        settings=settings,
        cognition=cognition,
        user_id="alice",
        corpora=("handbook",),
        provider=provider,
    )
    print("\n⑤ Agent 回答：", result.final.text if result.final else "（无）")

    await provider.aclose()
    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
