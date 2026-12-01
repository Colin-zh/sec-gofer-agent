"""示例 7：记忆写入闭环（remember：提取 → 门控 → 冲突 → 写入）。

演示：构造 Memory → remember 从对话提取候选 → gate 新颖性 → conflict supersede
→ 返回逐条明细（ConsolidationEntry）。

运行：uv run python tutorial/demos/07_memory_consolidation.py
前提：.env 配好模型（OPENAI_API_KEY / OPENAI_BASE_URL）。
embedding 用哈希（演示流程）；生产用 OpenAICompatibleEmbedder。
"""

import asyncio
import hashlib

from sec import OpenAIProvider, Settings
from sec.cognition import Memory
from sec.messages import Message
from sec.storage import Database


class HashEmbedder:
    """哈希向量（演示）：文本 → 8 维伪向量。生产换 OpenAICompatibleEmbedder。"""

    async def embed(self, texts):
        return [tuple(hashlib.md5(t.encode()).digest()[i] / 255.0 for i in range(8)) for t in texts]

    async def aclose(self) -> None:
        pass


async def main() -> None:
    settings = Settings.from_env()
    provider = OpenAIProvider(
        api_key=settings.openai_api_key or "",
        model=settings.openai_model,
        base_url=settings.openai_base_url,
        timeout=settings.timeout,
        max_output_tokens=settings.max_output_tokens,
        max_retries=settings.max_retries,
    )

    db = Database("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    memory = Memory(HashEmbedder(), db, provider)

    # ① 第一次对话：用户表达偏好 → 提取 + 写入（write）
    print("=== 第一次对话：我喜欢小狗 ===")
    r1 = await memory.remember([Message.user("我喜欢小狗")], scope="alice")
    print(
        f"汇总：extracted={r1.extracted} written={r1.written} "
        f"skipped={r1.skipped} superseded={r1.superseded}"
    )
    for e in r1.entries:
        print(f"  明细：{e.action} | {e.content} | id={e.memory_id}")

    # ② 第二次对话：用户改口 → 冲突 → supersede 旧记忆
    print("\n=== 第二次对话：我不喜欢小狗了 ===")
    r2 = await memory.remember([Message.user("我不喜欢小狗了")], scope="alice")
    print(
        f"汇总：extracted={r2.extracted} written={r2.written} "
        f"skipped={r2.skipped} superseded={r2.superseded}"
    )
    for e in r2.entries:
        print(f"  明细：{e.action} | {e.content} | id={e.memory_id} | related={e.related_id}")

    # ③ 检索验证：旧「喜欢小狗」已失效，新「不喜欢小狗」生效
    print("\n=== 检索验证 ===")
    evidence = await memory.retrieve("小狗", scopes=("alice",))
    for h in evidence.semantic_memories:
        print(f"  当前有效：{h.entry.content}（{h.entry.source}）")

    await db.close()
    await provider.aclose()


if __name__ == "__main__":
    asyncio.run(main())
