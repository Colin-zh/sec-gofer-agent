"""示例 6：长期记忆（检索证据注入 context）。

演示：构造 Memory（语义记忆 + 检索）→ 写入记忆 → run 传入 memory →
每 turn 前检索记忆证据注入 context（不落盘）→ 订阅检索事件观察轨迹。

运行：uv run python tutorial/demos/06_memory.py
前提：.env 配好模型（OPENAI_API_KEY / OPENAI_BASE_URL）。

embedding 默认用固定向量（演示流程，保证检索命中）；
生产用 OpenAICompatibleEmbedder 换真实语义向量（语义检索才有效）。
"""

import asyncio

from sec import Event, EventBus, OpenAIProvider, Settings, ToolRegistry, run
from sec.cognition import Cognition, Memory, MemoryEntry, SemanticStore
from sec.storage import Database
from sec.storage.models import SemanticRow
from sec.storage.vector_store import create_vector_store


class ConstEmbedder:
    """固定向量（演示用）：所有文本返回相同向量，保证检索命中。

    生产替换为 OpenAICompatibleEmbedder（真实语义向量，语义检索才有效）。
    """

    async def embed(self, texts):
        return [tuple(0.1 for _ in range(8)) for _ in texts]

    async def aclose(self) -> None:
        pass


async def main() -> None:
    settings = Settings.from_env()

    # ① 构造 provider（run 与 Memory 的 gate 共用）
    provider = OpenAIProvider(
        api_key=settings.openai_api_key or "",
        model=settings.openai_model,
        base_url=settings.openai_base_url,
        timeout=settings.timeout,
        max_output_tokens=settings.max_output_tokens,
        max_retries=settings.max_retries,
    )

    # ② 构造 Memory，写入一条客户偏好记忆
    db = Database("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    embedder = ConstEmbedder()
    semantic = SemanticStore(create_vector_store(embedder, db, SemanticRow))
    await semantic.add(
        MemoryEntry(
            content="客户A喜欢简短回复",
            type="preference",
            source="user",
            subject="客户A",
        )
    )
    memory = Memory(embedder, db, provider)

    # ③ 订阅检索事件：观察检索轨迹（query_hash 脱敏，命中只记 id/score，不复制内容）
    bus = EventBus()

    @bus.on(Event.RETRIEVE_STARTED)
    def on_started(event, ctx):
        print(f"[检索开始] query_hash={event.query_hash}")

    @bus.on(Event.RETRIEVE_COMPLETED)
    def on_completed(event, ctx):
        print(
            f"[检索完成] status={event.status} "
            f"命中={event.result_count} 耗时={event.latency:.3f}s ids={event.result_ids}"
        )

    # ④ run 传入 memory：每 turn 前检索记忆证据注入 context
    registry = ToolRegistry()
    result = await run(
        settings,
        registry,
        system_prompt="你是客服助手，根据记忆回答客户问题。",
        task="客户A喜欢什么回复风格？",
        provider=provider,
        bus=bus,
        cognition=Cognition(memory=memory),
    )

    # ⑤ 输出：检索证据已注入给模型，但未落盘到 session 树
    print(f"\n最终回答：{result.final.text if result.final else '（无）'}")
    print(
        f"session 树角色：{[m.role for m in result.messages]}"
        "（无 context —— 检索证据临时注入，不落盘）"
    )

    await db.close()
    await provider.aclose()


if __name__ == "__main__":
    asyncio.run(main())
