"""第 7 课：技能（渐进式披露：目录 → 正文 → 资源）。

跑法：uv run python tutorial/07-skills.py
"""

import asyncio
from pathlib import Path

from sec import Agent, Settings
from sec.cognition import ProceduralContext, ProceduralStore, SkillSource
from sec.storage import SessionStore

SKILLS_DIR = Path(__file__).parent / "skills"


def main() -> None:
    settings = Settings.from_env(log_level="WARNING")

    # ① 技能来源：扫描目录（只扫一层，每个子目录一个 SKILL.md）
    source = SkillSource(directories=[SKILLS_DIR])
    print("① 发现的技能（第一层：只有元数据，没读正文）：")
    for skill in source.discover():
        print(f"  - {skill.name}: {skill.description}")

    # ② 只要给目录：load_skill（第二层）+ read_skill_file（第三层）自动注册，
    #    技能目录自动注入 system prompt。不用手写任何工具。
    agent = Agent(
        name="reviewer",
        instructions="你是代码审查员。需要具体方法时先调 load_skill。",
        skills=SKILLS_DIR,
        read_only=True,
    )

    store = SessionStore()

    result = agent.run_sync(
        "我要审查一段 Python 代码，应该按什么顺序看？请先用 load_skill 加载 code-review。",
        settings=settings,
        store=store,
    )
    print("\n② 回答：")
    print((result.final.text if result.final else "（无）")[:200])

    print("\n③ 模型调了什么：")
    for message in result.messages:
        if message.role == "assistant" and message.has_tool_use():
            for use in message.tool_uses:
                print(f"  {use.name}({use.arguments})")

    print("\n④ 注册进本次 run 的工具：")
    print("  " + ", ".join(sorted(tool.spec.name for tool in agent.registry()._tools.values())))

    # ⑤ 另一种方式：调用方强制预加载（确定要用时，省一次工具往返）
    procedural = ProceduralStore(sources=[], skills=source)
    snapshot = asyncio.run(procedural.load(ProceduralContext(selected_skills=("code-review",))))
    print("\n⑤ 预加载 code-review 后注入 prompt 的片段：")
    print("  " + snapshot.render().split("## Selected skill methods")[1][:120].strip())


if __name__ == "__main__":
    main()
