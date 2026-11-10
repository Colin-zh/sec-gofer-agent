"""装配：把 `AgentDefinition` + 运行环境 → 一次 run 独有的可执行对象。

**为什么需要装配层**：

- `AgentDefinition` 只描述「用哪些资源」（可序列化）
- 真实 `Tool` / 技能来源 / 知识库过滤只在运行时才有
- **自动接入技能**：定义里写了 `skills=(...)`，装配时自动生成 `load_skill` 工具，
  用户不用手写 `make_skill_tool(source)`。

```python
resolved = assemble(
    definition,
    resolver=DefaultToolResolver(),
    host=HostResources(skills=procedural.skills),
)

resolved.registry            # 本次 run 独有的 ToolRegistry
resolved.selected_skills     # 需预注入正文的技能（load_mode="preload"）
resolved.corpora             # 知识库过滤（→ SearchFilters.corpora）
```

**不负责**：身份解析、权限决策、连接池生命周期、manifest 记录。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from sec.agent.bindings import AgentBindings, SkillBinding
from sec.agent.definition import AgentDefinition
from sec.runtime.handoff_tools import handoff_tool
from sec.runtime.resolver import ResolveError, ToolResolver
from sec.tools.builtins import make_skill_tool
from sec.tools.registry import ToolRegistry
from sec.tools.tool import Tool


@runtime_checkable
class SkillProvider(Protocol):
    """技能来源的最小契约（与 `tools.builtins.skill.SkillProvider` 同形）。"""

    def discover(self) -> Any: ...

    async def load(self, name: str) -> Any: ...


@dataclass(frozen=True, slots=True)
class HostResources:
    """宿主提供的共享资源（不属于本次 run，由宿主关闭）。"""

    skills: Any = None  # SkillSource（Procedural 的技能来源）
    memory: Any = None
    """预留：Cognition 门面。当前装配不消费它，记忆由 `run(cognition=)` 注入。"""
    agents: Any = None
    """交接目标：`Mapping[str, Agent]`（key = `ResourceRef.resource_id`）。

    **为什么给运行时 `Agent` 而不是 `AgentDefinition`**：交接目标的工具集/技能由
    宿主决定（它可能是另一个 definition，宿主自己 `assemble` 过）。SDK 不替宿主
    决定「目标的 registry 长什么样」——那是权限边界。
    """


@dataclass(slots=True)
class AssembledRun:
    """一次 run 独有的运行时对象（**不可序列化**）。"""

    definition: AgentDefinition
    registry: ToolRegistry
    selected_skills: tuple[str, ...] = ()
    corpora: tuple[str, ...] = ()
    knowledge_top_k: int = 5
    skill_tool: Tool | None = None
    """自动生成的 `load_skill` 适配器（无绑定技能时为 None）。"""

    def __post_init__(self) -> None:
        # registry 是本次 run 私有：不共享、不缓存
        if not isinstance(self.registry, ToolRegistry):
            raise TypeError("AssembledRun.registry must be a ToolRegistry")

    @property
    def name(self) -> str:
        return self.definition.name

    @property
    def instructions(self) -> str:
        return self.definition.instructions


class AssemblyError(ValueError):
    """装配失败（资源解析错误、工具重名、技能缺失等）。"""


def assemble(
    definition: AgentDefinition,
    *,
    resolver: ToolResolver,
    host: HostResources | None = None,
    builtins: tuple[Tool, ...] = (),
    extra_tools: tuple[Tool, ...] = (),
) -> AssembledRun:
    """把定义装配成一次 run 的可执行对象。

    Args:
        definition: 可序列化的 Agent 定义。
        resolver: 资源解析器（`builtin` / `python` / `mcp` / `http`）。
        host: 宿主共享资源（技能来源等）。
        builtins: 额外的内置工具（调用方显式给的，如 `Agent(read_only=False)` 的全集）。
        extra_tools: 本次 run 临时追加的工具（MCP 动态注册等）。

    Returns:
        `AssembledRun`：私有 registry + 需要预加载的技能 + 知识库过滤。

    Raises:
        AssemblyError: 资源解析失败或工具重名。
    """
    host = host or HostResources()
    bindings = definition.bindings

    registry = ToolRegistry()
    # ① 内置工具（先注册：自定义工具与它重名会立刻报错，不静默覆盖）
    for tool in builtins:
        _register(registry, tool)
    # ② 绑定里的工具引用
    for binding in bindings.tools:
        try:
            tool = resolver.resolve(binding.ref)
        except ResolveError as exc:
            raise AssemblyError(
                f"cannot resolve tool binding {binding.binding_id!r}: {exc}"
            ) from exc
        _register(registry, _with_alias(tool, binding.alias))
    # ③ 本次 run 临时工具
    for tool in extra_tools:
        _register(registry, tool)

    # ④ 技能：自动生成 load_skill + 收集需要预加载的正文
    skill_tool: Tool | None = None
    selected: tuple[str, ...] = ()
    if bindings.skills:
        skill_tool, selected = _assemble_skills(bindings, host)
        _register(registry, skill_tool)

    # ⑤ 交接工具（每个 binding 生成一个 transfer_to_*）
    if bindings.handoffs:
        _assemble_handoffs(definition, bindings, host, registry)

    # ⑥ 知识库过滤（→ SearchFilters.corpora）
    corpora = tuple(binding.ref.resource_id for binding in bindings.knowledge)
    top_k = bindings.knowledge[0].top_k if bindings.knowledge else 5

    return AssembledRun(
        definition=definition,
        registry=registry,
        selected_skills=selected,
        corpora=corpora,
        knowledge_top_k=top_k,
        skill_tool=skill_tool,
    )


def _register(registry: ToolRegistry, tool: Tool) -> None:
    try:
        registry.register(tool)
    except ValueError as exc:
        raise AssemblyError(str(exc)) from exc


def _assemble_handoffs(
    definition: AgentDefinition,
    bindings: Any,
    host: HostResources,
    registry: ToolRegistry,
) -> None:
    """按 `bindings.handoffs` 生成交接工具（`transfer_to_<alias>`）。"""

    agents = host.agents or {}
    for binding in bindings.handoffs:
        target = agents.get(binding.ref.resource_id)
        if target is None:
            raise AssemblyError(
                f"handoff binding {binding.binding_id!r} references unknown agent "
                f"{binding.ref.resource_id!r}; pass HostResources(agents={{...}})"
            )
        if binding.alias.startswith("transfer_to_"):
            raise AssemblyError(
                f"handoff alias {binding.alias!r} must not include the 'transfer_to_' prefix"
            )
        tool = handoff_tool(
            definition.name,
            target,
            name=f"transfer_to_{binding.alias}",
            description=binding.description or None,
        )
        _register(registry, tool)


def _with_alias(tool: Tool, alias: str) -> Tool:
    """alias 与工具原名不同时，复制一份改名的 Tool（不改原对象）。"""
    if tool.spec.name == alias:
        return tool
    from dataclasses import replace as _replace

    from sec.tools.tool import ToolSpec

    spec = ToolSpec(name=alias, description=tool.spec.description, parameters=tool.spec.parameters)
    return _replace(tool, spec=spec)


def _assemble_skills(bindings: AgentBindings, host: HostResources) -> tuple[Tool, tuple[str, ...]]:
    """自动生成 `load_skill` 适配器，并算出需要预注入正文的技能名。"""
    if host.skills is None:
        raise AssemblyError(
            "agent declares skill bindings but no skills source was provided (HostResources.skills)"
        )
    names = tuple(_skill_name(b) for b in bindings.skills)
    tool = make_skill_tool(host.skills, allowed=names)
    preload = tuple(b.alias for b in bindings.skills if b.load_mode == "preload")
    return tool, preload


def _skill_name(binding: SkillBinding) -> str:
    """技能在目录里的名字来自 `ResourceRef.resource_id`（alias 只影响 prompt 展示）。"""
    return binding.ref.resource_id
