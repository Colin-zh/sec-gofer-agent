"""技能加载工具：让模型按需拉取技能正文。

system prompt 里只有技能**元数据**（name + description + when_to_use）；
正文由模型调用 `load_skill` 按需取，避免上下文膨胀。

`tools` 是底层包，不依赖 `cognition`——这里只声明最小 Protocol，
`SkillSource` 结构化满足它（见 [[procedural]]）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, runtime_checkable

from sec.tools.tool import Tool, tool
from sec.utils.paths import PathEscapeError, checked_path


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
class SkillPackage(Protocol):
    """最小附带能力：技能包根目录（第三层资源读取用）。"""

    def package_root(self, name: str) -> Path | None: ...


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
    with_enum: bool = True,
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
        with_enum: 在 schema 里列出合法技能名（`enum`）。默认为真——模型编不出
            名字。代价是**本次 run 内**新增的技能要等下次 run 才看得到（快照）。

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

    if with_enum and source is not None:
        names = sorted({skill.name for skill in source.discover()})
        if allowed is not None:
            names = [n for n in names if n in set(allowed)]
        if names:
            load_skill.spec.parameters["properties"]["skill_name"]["enum"] = names
    return load_skill


def make_skill_resource_tool(
    source: SkillProvider | None,
    *,
    allowed: Sequence[str] | None = None,
    name: str = "read_skill_file",
) -> Tool:
    """构造「读取技能包内资源」的工具（渐进式披露的第三层）。

    第二层（`load_skill`）返回 `SKILL.md` 正文，正文里可能引用同包内的
    `scripts/check.py`、`templates/report.md`。模型需要原文时调这个工具。

    安全边界：路径必须落在该技能包的 `package_root` 内（`checked_path`），
    越界直接报错。**只读文本，不执行**——要跑脚本请走 `bash`，那里有护栏审批。
    """

    @tool(
        name=name,
        read_only=True,
        description=(
            "读取某个技能包内的资源文件（脚本源码、模板、示例）。"
            "path 相对于该技能目录，例如 scripts/check.py。只读文本，不执行。"
        ),
    )
    async def read_skill_file(skill_name: str, path: str) -> str:
        """按相对路径读取技能包内文件。"""
        if source is None:
            return "当前未配置技能来源（Procedural 未传 skills）。"
        names = {skill.name for skill in await asyncio.to_thread(source.discover)}
        if allowed is not None:
            names &= set(allowed)
        if skill_name not in names:
            listing = "、".join(sorted(names)) or "（可加载技能为空）"
            return f"未知或未授权的技能 {skill_name!r}。可加载：{listing}"
        package_of = getattr(source, "package_root", None)
        root = await asyncio.to_thread(package_of, skill_name) if package_of else None
        if root is None:
            return f"技能 {skill_name!r} 没有包目录（只注册了单个 SKILL.md）。"
        try:
            target = checked_path(Path(root) / path, Path(root), label="skill resource")
        except PathEscapeError as exc:  # 越界/不存在都返回文本，让模型自纠
            return f"无法读取 {path!r}：{exc}"
        if not target.is_file():
            return f"{path!r} 不是文件。"
        return await asyncio.to_thread(target.read_text, encoding="utf-8")

    return read_skill_file
