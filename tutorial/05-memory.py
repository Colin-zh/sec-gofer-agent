"""第 5 课：长期记忆（Memory + scopes + 自动维护）。

跑法：uv run python tutorial/05-memory.py

需要 .env 里配好 EMBEDDING_*（向量模型），否则建不了索引。
"""

import asyncio

from sec import Agent, Message, Settings
from sec.cognition import Memory
from sec.llm import OpenAICompatibleEmbedder, OpenAIProvider
from sec.storage import Database


async def main() -> None:
    settings = Settings.from_env(log_level="WARNING")
    provider = OpenAIProvider(
        api_key=settings.openai_api_key or "",
        model=settings.openai_model,
        base_url=settings.openai_base_url,
    )
    embedder = OpenAICompatibleEmbedder.from_settings(settings)

    db = Database("sqlite+aiosqlite:///:memory:")
    await db.create_tables()

    # ① 记忆门面：embedder + db + provider
    memory = Memory(embedder, db, provider, backend="sqlite")

    # ② 写：从对话里提取事实（scope 必填 = 谁的记忆）
    await memory.remember([Message.user("我喜欢简洁的回答，不要客套话。")], scope="alice")
    await memory.remember([Message.user("我的项目用 PostgreSQL。")], scope="alice")

    # ③ 读：只在 alice 的记忆里查
    bundle = await memory.retrieve("数据库用什么", top_k=3, scopes=("alice",))
    print("--- alice 查到的证据 ---")
    for hit in bundle.semantic_memories:
        print(f"  [{hit.score:.2f}] {hit.entry.content}")
    print(f"  （状态：{bundle.status}）")

    # ④ 隔离验证：bob 查不到 alice 的记忆
    other = await memory.retrieve("数据库用什么", top_k=3, scopes=("bob",))
    print(f"\n--- bob 查（应为空）：{len(other.semantic_memories)} 条 ---")

    # ⑤ 交给 Agent 用
    agent = Agent(name="assistant", instructions="回答前先看提供的记忆证据。")
    result = await agent.run(
        "我的数据库用什么？",
        settings=settings,
        memory=memory,
        user_id="alice",  # ← 记忆 scope 由它派生
        provider=provider,
    )
    print("\n--- Agent 回答 ---")
    print(result.final.text if result.final else "（无）")

    await provider.aclose()
    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
