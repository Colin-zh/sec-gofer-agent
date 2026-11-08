"""技能加载工具：让模型按需拉取技能正文。

system prompt 里只有技能**元数据**（name + description + when_to_use）；
正文由模型调用 `load_skill` 按需取，避免上下文膨胀。

`tools` 是底层包，不依赖 `cognition`——这里只声明最小 Protocol，
`SkillSource` 结构化满足它（见 [[procedural]]）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from sec.tools.tool import Tool, tool


@runtime_checkable
class SkillMeta(Protocol):
    """技能元数据的最小契约（`Skill` 满足）。

    用 `@property` 而非裸字段：`Skill` 是 `frozen=True` 的 dataclass（字段只读），
    裸字段声明的是可读写属性，pyright 会判定不兼容。
    """

    @property
    def name(self) -> str: ...
    @property
    def description(self) -> str: ...


@runtime_checkable
class SkillBlock(Protocol):
    """技能正文的最小契约（`ProceduralBlock` 满足）。"""

    @property
    def content(self) -> str: ...


@runtime_checkable
class SkillProvider(Protocol):
    """技能来源的最小契约（`SkillSource` 满足）。"""

    def discover(self) -> Sequence[SkillMeta]:
        """已发现技能（本工具只用 `.name`）。"""
        ...

    async def load(self, name: str) -> SkillBlock:
        """加载技能正文。"""
        ...


def make_skill_tool(
    source: SkillProvider | None,
    *,
    allowed: Sequence[str] | None = None,
    name: str = "load_skill",
) -> Tool:
    """构造「按需加载技能正文」的工具，让模型自己决定用哪个技能。

    与 `ProceduralContext.selected_skills` 并存不冲突：

    - 默认（`selected_skills=()`）→ 模型看到元数据列表，自己调 `load_skill`
    - 显式选中 → 正文已预注入，模型无需再调（省一次工具往返）

    Args:
        source: 技能来源，传 `procedural.skills`；`None` 时工具仍返回提示文本
            （保持工具集形状稳定，避免 prompt 里工具列表随配置抖动）。
        allowed: 白名单。`None` = 全部已发现技能可加载；给定则只允许其中的名字
            （多租户下按用户权限限定，且不向模型回显名单外的技能）。
        name: 工具名，默认 `load_skill`。

    Returns:
        `Tool`，可直接放进 `Agent(tools=...)`。

    Example:
        >>> procedural = Procedural(skills=SkillSource(directories=[Path("./skills")]))
        >>> agent = Agent(
        ...     name="reviewer",
        ...     instructions="需要具体方法时先调 load_skill。",
        ...     tools=(*base_tools, make_skill_tool(procedural.skills)),
        ... )
    """

    @tool(
        name=name,
        read_only=True,
        description=(
            "加载某个技能的方法正文。先用 Available skills 列表里的名字调用；"
            "已返回过的正文无需重复加载。"
        ),
    )
    async def load_skill(skill_name: str) -> str:
        """按名字加载技能正文（未知或未授权时返回可加载清单）。"""
        if source is None:
            return "当前未配置技能来源（Procedural 未传 skills）。"
        catalog = await asyncio.to_thread(source.discover)
        names = {skill.name for skill in catalog}
        if allowed is not None:
            names &= set(allowed)
        if skill_name not in names:
            listing = "、".join(sorted(names)) or "（无可加载技能）"
            return f"未知或未授权的技能 {skill_name!r}。可加载：{listing}"
        block = await source.load(skill_name)
        return block.content

    return load_skill
