"""第 5 课：长期记忆（Memory + scopes + 自动维护）。

跑法：uv run python tutorial/05-memory.py

需要 .env 里配好 EMBEDDING_*（向量模型），否则建不了索引。
"""

import asyncio

from sec import Agent, Message, Settings
from sec.cognition import Cognition
from sec.llm import OpenAICompatibleEmbedder, OpenAIProvider
from sec.storage import Database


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

    # ① 认知门面（事实记忆 + 可选知识/程序记忆）；这里只有事实记忆
    cognition = Cognition.build(embedder, db, provider)
    memory = cognition

    # ② 写：从对话里提取事实（scope 必填 = 谁的记忆）
    #    先清掉上次跑留下的数据，让输出可复现（生产里用 scope=user_id 做隔离/注销）
    await memory.clear(scopes=("alice", "bob"))
    r1 = await memory.remember([Message.user("我喜欢简洁的回答，不要客套话。")], scope="alice")
    r2 = await memory.remember([Message.user("我的项目用 PostgreSQL。")], scope="alice")
    # 提取是 LLM 调用，偶尔会返回空候选——打印出来，失败时能立刻看到
    print(f"（写入 {r1.written + r2.written} 条事实）")

    # ③ 读：只在 alice 的记忆里查
    #    use_gate=False：跳过 LLM 门控（教程要确定性；生产一般开着）
    bundle = await memory.retrieve("数据库用什么", top_k=3, scopes=("alice",), use_gate=True)
    print("--- alice 查到的证据 ---")
    for hit in bundle.semantic_memories:
        print(f"  [{hit.score:.2f}] {hit.entry.content}")
    print(f"  （状态：{bundle.status}）")

    # ④ 隔离验证：bob 查不到 alice 的记忆
    other = await memory.retrieve("数据库用什么", top_k=3, scopes=("bob",), use_gate=True)
    print(f"\n--- bob 查（应为空）：{len(other.semantic_memories)} 条 ---")

    # ⑤ 交给 Agent 用
    # read_only=True：只用记忆证据回答，别去读项目文件（否则模型会翻 .env）
    agent = Agent(
        name="assistant",
        instructions=(
            "只根据对话中提供的记忆证据回答。**不要调用任何工具**"
            "（不要 read/ls/grep/find 任何文件）。证据里没有的信息就说不知道。"
        ),
        read_only=True,
    )
    result = await agent.run(
        "我的数据库用什么？",
        settings=settings,
        cognition=cognition,
        user_id="alice",  # ← 记忆 scope 由它派生
        provider=provider,
    )
    print("\n--- Agent 回答 ---")
    print(result.final.text if result.final else "（无）")

    await provider.aclose()
    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
