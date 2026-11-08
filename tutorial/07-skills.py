"""第 7 课：技能（SKILL.md + selected_skills + load_skill）。

跑法：uv run python tutorial/07-skills.py
"""

import asyncio
from pathlib import Path

from sec import Agent, Settings
from sec.cognition import ProceduralContext, ProceduralStore, SkillSource
from sec.tools import tool
from sec.tools.builtins import make_skill_tool

SKILLS_DIR = Path(__file__).parent / "skills"


@tool(read_only=True)
def read_skill_file(path: str) -> str:
    """读技能目录里的文件（演示用）。"""
    return Path(path).read_text(encoding="utf-8")


def main() -> None:
    settings = Settings.from_env(log_level="WARNING")

    # ① 技能来源：扫描目录（只扫一层，每个子目录一个 SKILL.md）
    source = SkillSource(directories=[SKILLS_DIR])
    print("① 发现的技能：")
    for skill in source.discover():
        print(f"  - {skill.name}: {skill.description}")

    agent = Agent(
        name="reviewer",
        instructions="你是代码审查员。需要具体方法时先调 load_skill。",
        # ② 让模型能按需加载技能正文（不用自己写工具）
        tools=(make_skill_tool(source), read_skill_file),
        read_only=True,
    )

    result = agent.run_sync(
        "我要审查一段 Python 代码，应该按什么顺序看？请先用 load_skill 加载 code-review。",
        settings=settings,
    )
    print("\n② 回答：")
    print((result.final.text if result.final else "（无）")[:200])

    print("\n③ 模型调了什么：")
    for message in result.messages:
        if message.role == "assistant" and message.has_tool_use():
            for use in message.tool_uses:
                print(f"  {use.name}({use.arguments})")

    # ④ 另一种方式：调用方强制预加载（确定要用时）
    procedural = ProceduralStore(sources=[], skills=source)
    snapshot = asyncio.run(procedural.load(ProceduralContext(selected_skills=("code-review",))))
    print("\n④ 预加载 code-review 后注入 prompt 的片段：")
    print("  " + snapshot.render().split("## Selected skill methods")[1][:120].strip())


if __name__ == "__main__":
    main()
