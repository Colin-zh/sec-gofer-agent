"""示例 4：会话续跑（跨 run 恢复历史）。

演示：会话树持久化到 SQLite → 第一次 run 返回 session_id → 第二次 run 传 session_id 恢复完整对话。

运行：uv run python tutorial/demos/04_session_resume.py
前提：.env 里配好 OPENAI_API_KEY（参考 .env.example）
说明：运行后生成 session.db（会话持久化文件），可随时删除。
"""

import asyncio

from sec import Database, SessionStore, Settings, ToolRegistry, run


async def main() -> None:
    # ① 建库建表：会话树持久化到 SQLite 文件（生产可用 postgres）
    db = Database("sqlite+aiosqlite:///./session.db")
    await db.create_tables()
    store = SessionStore("database", db)

    settings = Settings.from_env()
    registry = ToolRegistry()

    # ② 第一次 run：问北京天气，返回 result.session_id（会话树已落盘）
    result1 = await run(
        settings=settings,
        registry=registry,
        system_prompt="你是一个天气助手。",
        task="北京今天天气怎么样？",
        store=store,
    )
    print(f"第一轮回答：{result1.final.text if result1.final else '（无）'}")
    print(f"会话 ID：{result1.session_id}")

    # ③ 第二次 run：传 session_id，自动加载第一轮的完整对话
    result2 = await run(
        settings=settings,
        registry=registry,
        system_prompt="你是一个天气助手。",
        task="那上海呢？",
        store=store,
        session_id=result1.session_id,  # ← 续跑关键：传入会话 id
    )
    print(f"\n第二轮回答：{result2.final.text if result2.final else '（无）'}")

    # ④ 验证：第二轮的消息历史包含第一轮（模型记得「北京」的上下文）
    print(f"\n完整消息数：{len(result2.messages)}（第一轮 2 条 + 第二轮 2 条 = 4 条）")

    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
