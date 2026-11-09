"""第 9 课：多用户（user_id 一处驱动全部隔离）。

跑法：uv run python tutorial/09-multiuser.py

需要 .env 里配好 EMBEDDING_*。
"""

import asyncio

from sec import Agent, Message, Settings
from sec.cognition import Cognition, Memory
from sec.llm import OpenAICompatibleEmbedder, OpenAIProvider
from sec.storage import Database, SessionStore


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
    cognition = Cognition(memory=Memory(embedder, db, provider))
    memory = cognition
    store = SessionStore("database", db)

    # ① 一个 Agent 实例，服务两个用户（Agent 无状态）
    agent = Agent(name="assistant", instructions="你是一个助手，记住用户说过的事。")

    # 从零开始（生产里不需要；这里保证重复跑输出一致）
    await memory.clear(scopes=("alice", "bob"))

    # alice 的记忆
    await memory.remember([Message.user("我的项目叫 Aurora")], scope="alice")
    await memory.remember([Message.user("我的项目叫 Phoenix")], scope="bob")

    print("=== alice ===")
    alice = await agent.run(
        "我的项目叫什么？",
        settings=settings,
        cognition=cognition,
        store=store,
        user_id="alice",  # ← 一处驱动：会话归属 + 记忆 scope
        provider=provider,
    )
    print("  回答：", (alice.final.text if alice.final else "（无）")[:60])
    print("  session_id:", (alice.session_id or "")[:12], "...")

    print("\n=== bob（同一个 agent 实例）===")
    bob = await agent.run(
        "我的项目叫什么？",
        settings=settings,
        cognition=cognition,
        store=store,
        user_id="bob",
        provider=provider,
    )
    print("  回答：", (bob.final.text if bob.final else "（无）")[:60])

    # ② 会话隔离：bob 拿 alice 的 session_id 读不到
    print("\n=== 会话归属校验 ===")
    stolen = await store.load(alice.session_id or "", user_id="bob")
    print("  bob 用 alice 的 session_id 读：", "读到（❌ 泄露）" if stolen else "None（✅ 隔离）")

    # ③ 记忆隔离：直接查也查不到
    print("\n=== 记忆隔离校验 ===")
    bundle = await memory.retrieve("项目叫什么", top_k=5, scopes=("alice",), use_gate=False)
    leaked = [h.entry.content for h in bundle.semantic_memories if "Phoenix" in h.entry.content]
    print("  alice 查到 bob 的项目：", f"{len(leaked)} 条（应为 0）")

    await provider.aclose()
    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
