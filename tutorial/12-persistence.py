"""第 12 课：Agent 存进数据库（AgentDefinition + run_definition）。

跑法：uv run python tutorial/12-persistence.py
"""

import json
from dataclasses import asdict

from sec import AgentDefinition, Settings
from sec.agent.bindings import AgentBindings, ResourceRef, SkillBinding, ToolBinding
from sec.agent.definition import AgentId
from sec.runtime import DefaultToolResolver, run_definition
from sec.storage import SessionStore


def encode(definition: AgentDefinition) -> str:
    """序列化：asdict 出来的全是纯数据。"""
    return json.dumps(asdict(definition), ensure_ascii=False)


def decode(payload: str) -> AgentDefinition:
    """反序列化（生产里应由平台提供正式的编解码）。"""
    data = json.loads(payload)
    b = data["bindings"]
    return AgentDefinition(
        id=AgentId(data["id"]),
        name=data["name"],
        instructions=data["instructions"],
        description=data["description"],
        schema_version=data["schema_version"],
        bindings=AgentBindings(
            tools=tuple(
                ToolBinding(
                    t["binding_id"],
                    ResourceRef(t["ref"]["namespace"], t["ref"]["resource_id"]),
                    t["alias"],
                )
                for t in b["tools"]
            ),
            skills=tuple(
                SkillBinding(
                    s["binding_id"],
                    ResourceRef(s["ref"]["namespace"], s["ref"]["resource_id"]),
                    s["alias"],
                    s["load_mode"],
                )
                for s in b["skills"]
            ),
        ),
    )


def main() -> None:
    settings = Settings.from_env(log_level="WARNING")

    # ① 定义：纯声明，不持有函数 / 连接
    definition = AgentDefinition(
        id=AgentId("reader-1"),
        name="reader",
        instructions="你需要用工具查看文件后再回答，回答简短。",
        description="一个只读的文件检查助手",
        bindings=AgentBindings(
            tools=(ToolBinding("t1", ResourceRef("builtin", "read"), "read"),),
        ),
    )
    print("① 定义已构造（纯数据）")

    # ② 存：asdict → JSON（可存进任何 DB 的 TEXT/JSONB 列）
    payload = encode(definition)
    print(f"② 序列化 {len(payload)} 字节")
    print("  ", payload[:100], "...")

    # ③ 读：JSON → 定义（服务重启后从这里恢复）
    restored = decode(payload)
    print("③ 反序列化：", restored.id, "/", restored.name)
    print("   与原定义相等：", restored == definition)

    # ④ 跑：定义 → 装配 → 执行（不用手工搬 registry / system_prompt）
    import asyncio

    async def run_it() -> None:
        result = await run_definition(
            restored,
            "用 read 看一下 pyproject.toml 的 name 字段",
            settings=settings,
            resolver=DefaultToolResolver(),
            # 不传 store 会按 .env 建（配了 SEC_DATABASE_URL 就落库）
            store=SessionStore(),
        )
        print("\n④ 回答：", (result.final.text if result.final else "（无）")[:80])

    asyncio.run(run_it())


if __name__ == "__main__":
    main()
