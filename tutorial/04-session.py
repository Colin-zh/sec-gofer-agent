"""第 4 课：多轮对话（session_id + store）。

跑法：uv run python tutorial/04-session.py
"""

from sec import Agent, Settings
from sec.storage import Database, SessionStore


def main() -> None:
    settings = Settings.from_env(log_level="WARNING")

    # ① 自己持有一个 store：续跑的前提
    #    存储直接用 .env 的 SEC_DATABASE_URL（PostgreSQL）；
    #    没配就退回本地 SQLite 文件——两者都能跨进程续跑。
    db_url = settings.database_url or "sqlite+aiosqlite:///tutorial-session.db"
    store = SessionStore("database", Database(db_url))

    agent = Agent(name="assistant", instructions="你是一个助手，记住用户告诉你的事。")

    # ② 第一轮
    first = agent.run_sync(
        "我叫 Howl，我的项目叫 sec-gofer-agent。",
        settings=settings,
        store=store,  # ← 关键
    )
    print("第 1 轮:", (first.final.text if first.final else "")[:50])
    print("session_id:", first.session_id)

    # ③ 第二轮：传回 session_id，模型能看到上一轮
    second = agent.run_sync(
        "我叫什么？项目叫什么？",
        settings=settings,
        store=store,  # ← 同一个 store
        session_id=first.session_id,  # ← 同一个会话
    )
    print("第 2 轮:", (second.final.text if second.final else "")[:60])

    # ④ 看会话里到底存了什么
    print("\n--- 会话里的 4 条消息 ---")
    for index, message in enumerate(second.messages):
        print(f"  [{index}] {message.role:<9} {(message.text or '')[:40]}")


if __name__ == "__main__":
    main()
