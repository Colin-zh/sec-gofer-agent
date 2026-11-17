"""从目录加载 Agent（Harness 形态）。

一个 agent 一个目录：

```text
harness/code-reviewer/
├── harness.yaml        # 声明：工具 / 技能 / 交接
├── instructions.md     # system prompt
├── runtime.yaml        # read_only / max_steps / max_handoffs
└── skills/<name>/SKILL.md
```

设计文档：`docs/notes/SecGoferAgent/evaluation/harness.md`

**为什么同时产出 `definition` 和 `agent`**：`AgentDefinition` 是声明（可序列化、可 diff），
`Agent` 是可执行载体（`registry()` 生成工具、handoff 需要实例）。两者字段必须一致，
由本模块保证——这是 [[agent/definition]] 里 `RuntimePolicy` 缺口落地前的临时双轨。
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from sec.agent.agent import Agent
from sec.agent.bindings import (
    AgentBindings,
    HandoffBinding,
    ResourceRef,
    SkillBinding,
    ToolBinding,
)
from sec.agent.definition import (
    AgentDefinition,
    AgentId,
    AgentPolicy,
    RuntimePolicy,
    SubagentProfile,
)
from sec.runtime.resolver import DefaultToolResolver, ToolResolver
from sec.tools.tool import Tool

try:
    import yaml
except ImportError as exc:  # pragma: no cover - 依赖未安装时的明确提示
    raise ImportError(
        "harness 需要 PyYAML：`uv add pyyaml` 或 `pip install 'sec-gofer-agent[harness]'`"
    ) from exc


__all__ = [
    "HarnessError",
    "LoadedAgent",
    "RuntimeConfig",
    "load_agent",
    "load_all",
    "save",
]


# 只读内置工具（与 `Agent(read_only=True)` 的收窄集合一致）
_READ_ONLY_BUILTINS = frozenset({"read", "ls", "grep", "find"})
_SUPPORTED_SCHEMA = 1


class HarnessError(ValueError):
    """目录不规范、字段非法、引用缺失。"""


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    """`runtime.yaml` 的**原始内容**（加载期中间结构）。

    `read_only` 归 `AgentPolicy`，`max_steps` / `max_handoffs` 归 `RuntimePolicy`——
    拆完就落进 `AgentDefinition`，不再是 `LoadedAgent` 的独立字段。
    """

    read_only: bool = False
    max_steps: int | None = None
    max_handoffs: int | None = None

    def to_policy(self) -> RuntimePolicy:
        return RuntimePolicy(max_steps=self.max_steps, max_handoffs=self.max_handoffs)


@dataclass(frozen=True, slots=True)
class LoadedAgent:
    """一个目录加载出来的两副面孔。"""

    definition: AgentDefinition
    agent: Agent
    root: Path

    @property
    def name(self) -> str:
        return self.definition.name

    @property
    def runtime(self) -> RuntimePolicy:
        """运行预算 —— 现在住在 `AgentDefinition.runtime` 里。"""
        return self.definition.runtime

    def run_kwargs(self) -> dict[str, Any]:
        """直接喂给 `run()` 的运行参数（只含显式声明过的字段）。"""
        kwargs: dict[str, Any] = {}
        if self.runtime.max_steps is not None:
            kwargs["max_steps"] = self.runtime.max_steps
        if self.runtime.max_handoffs is not None:
            kwargs["max_handoffs"] = self.runtime.max_handoffs
        return kwargs


# ── 内部：读取阶段（只解析，不构造 Agent）────────────────────


@dataclass(frozen=True, slots=True)
class _Spec:
    """一个目录的「已解析但尚未连线」的中间形态。

    分两阶段是因为 handoff 需要**目标 Agent 的实例**，而 `Agent` 是 frozen——
    必须先读完所有目录，才能按拓扑序构造。
    """

    root: Path
    name: str
    definition: AgentDefinition
    tools: tuple[Tool, ...]
    skills_dir: Path | None
    runtime: RuntimeConfig
    handoff_targets: tuple[str, ...]


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise HarnessError(f"missing {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise HarnessError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise HarnessError(f"{path} must contain a mapping at top level")
    return data


def _read_runtime(path: Path | None) -> RuntimeConfig:
    if path is None:
        return RuntimeConfig()
    data = _read_yaml(path)
    max_steps = data.get("max_steps")
    max_handoffs = data.get("max_handoffs")
    for field_name, value in (("max_steps", max_steps), ("max_handoffs", max_handoffs)):
        if value is not None and (not isinstance(value, int) or value < 0):
            raise HarnessError(f"{path}: {field_name} must be a non-negative integer")
    return RuntimeConfig(
        read_only=bool(data.get("read_only", False)),
        max_steps=max_steps,
        max_handoffs=max_handoffs,
    )


def _read_as_subagent(raw: object, where: Path) -> SubagentProfile | None:
    """`as_subagent:` 块 → `SubagentProfile`。

    **没写 = `None` = 不允许被 `ref: agent:` 引用**（默认关闭，因为递归装配
    子 agent 会拉起它全部的工具/技能/MCP）。
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise HarnessError(f"{where}: as_subagent must be a mapping")
    max_turns = raw.get("max_turns")
    if max_turns is not None and (not isinstance(max_turns, int) or max_turns < 1):
        raise HarnessError(f"{where}: as_subagent.max_turns must be a positive integer")
    other = set(raw) - {"read_only", "max_turns"}
    if other:
        raise HarnessError(f"{where}: as_subagent has unknown keys: {sorted(other)}")
    try:
        return SubagentProfile(read_only=bool(raw.get("read_only", False)), max_turns=max_turns)
    except ValueError as exc:
        raise HarnessError(f"{where}: {exc}") from exc


def _split_ref(raw: str, *, where: Path) -> ResourceRef:
    """`builtin:read` → `ResourceRef("builtin", "read")`。"""
    namespace, sep, resource_id = raw.partition(":")
    if not sep or not namespace or not resource_id:
        raise HarnessError(f"{where}: ref {raw!r} must be 'namespace:resource_id'")
    return ResourceRef(namespace=namespace, resource_id=resource_id)


def _load_local_tool(directory: Path, target: str) -> Tool:
    """加载 agent 目录下 `tools/` 里的本地工具（`local:` namespace）。

    `target` 形如 `calc.py:calc`（文件:属性名）或 `calc.py`（属性名默认文件 stem）。
    用 `spec_from_file_location` 从文件加载模块，**不碰 sys.path**（避免跨 agent 污染），
    合成唯一模块名 `sec.harness._local.<agent>.<file>`。

    **信任边界**：`exec_module` 会跑模块顶层代码（load 期执行）。假设 agent 作者 =
    可信主体（决策 A），多租户沙箱另议。
    """
    file_name, _, qualname = target.partition(":")
    if not file_name:
        raise HarnessError(f"{directory}/harness.yaml: local ref must be 'file[:qualname]'")
    if not file_name.endswith(".py"):
        file_name = f"{file_name}.py"
    qualname = qualname or file_name[:-3]  # 默认 = 文件 stem
    tool_path = directory / "tools" / file_name
    if not tool_path.is_file():
        raise HarnessError(f"missing local tool file {tool_path}")

    module_name = f"sec.harness._local.{directory.name}.{file_name[:-3]}"
    spec = importlib.util.spec_from_file_location(module_name, tool_path)
    if spec is None or spec.loader is None:
        raise HarnessError(f"cannot load local tool {tool_path}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001 — 工具代码报错要转成 HarnessError
        raise HarnessError(f"error executing local tool {tool_path}: {exc}") from exc

    obj: Any = module
    for part in qualname.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            raise HarnessError(f"{tool_path} has no attribute {qualname!r}")
    if not isinstance(obj, Tool):
        raise HarnessError(
            f"{target!r} resolves to {type(obj).__name__}, not a Tool; decorate it with @tool"
        )
    return obj


def _read_spec(
    directory: Path,
    resolver: ToolResolver,
    cfg: dict[str, Any] | None = None,
) -> _Spec:
    if cfg is None:
        cfg = _read_yaml(directory / "harness.yaml")

    schema = cfg.get("schema_version", 1)
    if schema != _SUPPORTED_SCHEMA:
        raise HarnessError(
            f"{directory}/harness.yaml: unsupported schema_version {schema!r} "
            f"(this SDK supports {_SUPPORTED_SCHEMA})"
        )

    name = cfg.get("name") or directory.name
    if not isinstance(name, str) or not name.strip():
        raise HarnessError(f"{directory}/harness.yaml: name must be a nonempty string")

    instructions_file = cfg.get("instructions", "instructions.md")
    instructions_path = directory / str(instructions_file)
    if not instructions_path.is_file():
        raise HarnessError(f"missing {instructions_path}")
    instructions = instructions_path.read_text(encoding="utf-8")

    runtime = _read_runtime(directory / str(cfg["runtime"]) if cfg.get("runtime") else None)

    # ── 工具 ──
    tool_bindings: list[ToolBinding] = []
    extra_tools: list[Tool] = []
    #: `harness.yaml` 里**显式列出的**内置工具。一个都没列 → `None`（按 `read_only`）。
    #: 列了 → **只加载列出来的那些**（显式声明胜过 `read_only` 的批量语义）。
    declared_builtins: list[str] = []
    for index, item in enumerate(cfg.get("tools") or ()):
        if not isinstance(item, dict) or "ref" not in item:
            raise HarnessError(f"{directory}/harness.yaml: tools[{index}] must have 'ref'")
        ref = _split_ref(str(item["ref"]), where=directory / "harness.yaml")
        raw_desc = item.get("description")
        # 默认别名：取 resource_id 最后一段（`local:calc.py:calc` → `calc`、
        # `python:host:calc` → `calc`）；builtin/agent 的 resource_id 无冒号，直接用。
        # 但 `local:` 要先加载文件才知道工具真名，所以先解析再定别名（只加载一次）。
        if ref.namespace == "local":
            tool = _load_local_tool(directory, ref.resource_id)
            default_alias = tool.spec.name
        else:
            tool = None
            default_alias = ref.resource_id.rsplit(":", 1)[-1]
        alias = str(item.get("alias") or default_alias)
        tool_bindings.append(
            ToolBinding(
                binding_id=f"tool-{alias}",
                ref=ref,
                alias=alias,
                # 只为 `ref: agent:` 而设：决定模型何时委托子 agent
                description=str(raw_desc) if raw_desc is not None else None,
            )
        )
        if ref.namespace == "agent":
            # **子 agent 不进 `Agent.tools`**：`as_tool` 需要 `Settings`/provider，
            # 只能在装配期（持有这些的那一层）创建。这里只留下引用。
            continue
        if ref.namespace == "builtin":
            # 内置工具**不进 `Agent.tools`**（那会重复注册）。但要把名字记下来：
            # 显式列了 `builtin:xxx` 就只加载这些 —— 否则「我在 yaml 里写了
            # `tools: [builtin:ls]`」会以为只给 ls，实际全给了（实测：`lead`
            # 连 `bash` 都有，模型自己动手，子 agent 一次没被调）。
            declared_builtins.append(ref.resource_id)
            if runtime.read_only and ref.resource_id not in _READ_ONLY_BUILTINS:
                raise HarnessError(
                    f"{directory}/harness.yaml: builtin tool {ref.resource_id!r} "
                    f"is not available when read_only=true "
                    f"(allowed: {sorted(_READ_ONLY_BUILTINS)})"
                )
            continue
        if tool is None:
            tool = resolver.resolve(ref)
        extra_tools.append(tool if alias == tool.spec.name else _renamed(tool, alias))

    # ── 技能 ──
    skill_bindings: list[SkillBinding] = []
    skill_dirs: list[Path] = []
    for index, item in enumerate(cfg.get("skills") or ()):
        raw_dir = item.get("dir") if isinstance(item, dict) else item
        if not raw_dir:
            raise HarnessError(f"{directory}/harness.yaml: skills[{index}] must have 'dir'")
        skill_path = (directory / str(raw_dir)).resolve()
        if not skill_path.is_dir():
            raise HarnessError(f"missing skill directory {skill_path}")
        skill_dirs.append(skill_path)
        for pkg in sorted(p for p in skill_path.iterdir() if (p / "SKILL.md").is_file()):
            skill_bindings.append(
                SkillBinding(
                    binding_id=f"skill-{pkg.name}",
                    ref=ResourceRef(namespace="skill", resource_id=pkg.name),
                    alias=pkg.name,
                )
            )

    # ── 交接 ──
    handoff_bindings: list[HandoffBinding] = []
    handoff_targets: list[str] = []
    for index, item in enumerate(cfg.get("handoffs") or ()):
        if not isinstance(item, dict) or "target" not in item:
            raise HarnessError(f"{directory}/harness.yaml: handoffs[{index}] must have 'target'")
        target = str(item["target"])
        alias = str(item.get("alias") or target)
        handoff_bindings.append(
            HandoffBinding(
                binding_id=f"handoff-{alias}",
                ref=ResourceRef(namespace="agent", resource_id=target),
                alias=alias,
                description=str(item.get("description") or ""),
            )
        )
        handoff_targets.append(target)

    tool_aliases = {b.alias for b in tool_bindings}
    handoff_aliases = {b.alias for b in handoff_bindings}
    clash = tool_aliases & handoff_aliases
    if clash:
        raise HarnessError(
            f"{directory}/harness.yaml: tool and handoff aliases share one namespace: "
            f"{sorted(clash)}"
        )

    as_subagent = _read_as_subagent(cfg.get("as_subagent"), directory / "harness.yaml")
    if as_subagent is not None and as_subagent.read_only and not runtime.read_only:
        # **两个 `read_only` 必须一致**：`AgentPolicy.read_only` 决定加载哪批内置工具，
        # `as_subagent.read_only` 只是「我保证只读，调用方可以并行」的声明。
        # 不自相矛盾要在**加载期**就抦住（用户看得懂哪份 yaml 错了），
        # 不能拖到装配期才报。
        raise HarnessError(
            f"{directory}/harness.yaml: as_subagent.read_only=true requires "
            f"runtime read_only: true (otherwise it still binds edit/write/bash). "
            f"Put `read_only: true` in a runtime.yaml and reference it via "
            f"`runtime: runtime.yaml` in harness.yaml — **a runtime.yaml that is not "
            f"referenced is silently ignored**."
        )

    definition = AgentDefinition(
        id=AgentId(str(cfg.get("id") or name)),
        name=name,
        instructions=instructions,
        description=str(cfg.get("description") or ""),
        bindings=AgentBindings(
            tools=tuple(tool_bindings),
            skills=tuple(skill_bindings),
            handoffs=tuple(handoff_bindings),
        ),
        policy=AgentPolicy(
            read_only=runtime.read_only,
            # **判据是「有没有写 `tools:` 这一节」，不是「列了几个 builtin」**：
            # `tools: [ref: agent:xxx]`（纯协调者）也是「写了 tools 但一个
            # builtin 都没列」→ 必须给 `()`（零内置工具）。
            # 按 `declared_builtins` 是否非空判断会把这种情况当成「没写 tools」
            # → 回落 `read_only` 批量给 4 个 → 模型自己查，委派形同虚设（实测）。
            builtin_tools=tuple(declared_builtins) if cfg.get("tools") else None,
        ),
        runtime=runtime.to_policy(),
        as_subagent=as_subagent,
    )

    return _Spec(
        root=directory,
        name=name,
        definition=definition,
        tools=tuple(extra_tools),
        skills_dir=skill_dirs[0] if len(skill_dirs) == 1 else None,
        runtime=runtime,
        handoff_targets=tuple(handoff_targets),
    )


def _renamed(tool: Tool, alias: str) -> Tool:
    """给非内置工具换一个模型可见名（`spec.name` → `alias`）。"""
    if tool.spec.name == alias:
        return tool
    return replace(tool, spec=replace(tool.spec, name=alias))


# ── 内部：索引与连线 ────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Index:
    """`root` 下所有 agent 目录的**轻量**索引。

    只读 yaml 的 `name`（不解析工具/技能/instructions）——这样「扫描」不会被
    某个目录的资源错误打断，`load_agent` 也不会被无关目录传染。
    """

    by_name: dict[str, Path]
    duplicates: dict[str, tuple[Path, ...]]
    broken: dict[Path, str]


def _scan_index(root: Path) -> _Index:
    by_name: dict[str, Path] = {}
    duplicates: dict[str, tuple[Path, ...]] = {}
    broken: dict[Path, str] = {}

    for directory in sorted(p for p in root.iterdir() if p.is_dir()):
        cfg_path = directory / "harness.yaml"
        if not cfg_path.is_file():
            continue
        try:
            data = _read_yaml(cfg_path)
            name = data.get("name") or directory.name
            if not isinstance(name, str) or not name.strip():
                raise HarnessError(f"{cfg_path}: name must be a nonempty string")
        except HarnessError as exc:
            broken[directory] = str(exc)
            continue

        if name in by_name:
            duplicates[name] = (*duplicates.get(name, (by_name[name],)), directory)
        else:
            by_name[name] = directory
    return _Index(by_name=by_name, duplicates=duplicates, broken=broken)


def _load_one(
    directory: Path,
    *,
    index: _Index,
    resolver: ToolResolver,
    cache: dict[Path, LoadedAgent],
    stack: tuple[str, ...],
) -> LoadedAgent:
    """加载 `directory` 及其 handoff 传递闭包（按需，不碰无关目录）。"""
    cached = cache.get(directory)
    if cached is not None:
        return cached

    spec = _read_spec(directory, resolver)
    if spec.name in stack:
        cycle = " -> ".join((*stack, spec.name))
        raise HarnessError(
            f"cyclic handoff {cycle}: `Agent.handoffs` is a frozen field, so a cycle "
            f"cannot be constructed. Break it by having one side handle the task itself."
        )

    targets: list[Agent] = []
    for target_name in spec.handoff_targets:
        target_dir = index.by_name.get(target_name)
        if target_dir is None:
            reason = (
                " (ambiguous: multiple directories share this name)"
                if target_name in index.duplicates
                else ""
            )
            raise HarnessError(
                f"{spec.root}/harness.yaml: handoff target {target_name!r} not found under "
                f"{spec.root.parent}{reason}"
            )
        targets.append(
            _load_one(
                target_dir,
                index=index,
                resolver=resolver,
                cache=cache,
                stack=(*stack, spec.name),
            ).agent
        )

    agent = Agent(
        name=spec.name,
        instructions=spec.definition.instructions,
        description=spec.definition.description,
        tools=spec.tools,
        handoffs=tuple(targets),
        read_only=spec.runtime.read_only,
        # `builtin_tools=()` → 纯协调者（只能委派）。`None` → 按 read_only 批量。
        builtin_tools=spec.definition.policy.builtin_tools,
        skills=spec.skills_dir,
        runtime=spec.definition.runtime,
    )
    loaded = LoadedAgent(
        definition=spec.definition,
        agent=agent,
        root=spec.root,
    )
    cache[directory] = loaded
    return loaded


def load_all(
    root: Path | str,
    *,
    resolver: ToolResolver | None = None,
) -> dict[str, LoadedAgent]:
    """加载 `root` 下**所有** agent（严格：任何坏目录都报错）。

    handoff 目标必须在**同一个 root** 下——这是刻意的：目录树的父级就是权限边界，
    loader 不会跨树去找目标（防止「clone 一个目录就拿到别处的权限」）。
    """
    root_path = Path(root).resolve()
    if not root_path.is_dir():
        raise HarnessError(f"not a directory: {root_path}")

    index = _scan_index(root_path)
    if index.broken:
        details = "; ".join(f"{d}: {msg}" for d, msg in sorted(index.broken.items()))
        raise HarnessError(f"broken agent directories under {root_path}: {details}")
    if index.duplicates:
        details = "; ".join(
            f"{name!r} in {[str(d) for d in dirs]}"
            for name, dirs in sorted(index.duplicates.items())
        )
        raise HarnessError(f"duplicate agent names under {root_path}: {details}")
    if not index.by_name:
        raise HarnessError(f"no agent directories (with harness.yaml) under {root_path}")

    resolver = resolver or DefaultToolResolver()
    cache: dict[Path, LoadedAgent] = {}
    for directory in index.by_name.values():
        _load_one(directory, index=index, resolver=resolver, cache=cache, stack=())
    return {name: cache[directory] for name, directory in index.by_name.items()}


def save(loaded: LoadedAgent, *, directory: Path | str | None = None) -> Path:
    """把 `LoadedAgent` 写回目录（`directory` 默认原地覆盖）。

    **只写声明**（`harness.yaml` / `instructions.md` / `runtime.yaml`）；
    技能目录原样保留——它们是外部资源，不是 `definition` 的快照。
    """
    target = Path(directory) if directory is not None else loaded.root
    target.mkdir(parents=True, exist_ok=True)
    d = loaded.definition

    (target / "instructions.md").write_text(d.instructions, encoding="utf-8")

    skill_dirs = _skill_dirs(loaded)
    harness = {
        "schema_version": d.schema_version,
        "id": str(d.id),
        "name": d.name,
        "description": d.description,
        "instructions": "instructions.md",
        "runtime": "runtime.yaml",
        "tools": [{"ref": str(t.ref), "alias": t.alias} for t in d.bindings.tools],
    }
    if skill_dirs:
        harness["skills"] = [{"dir": p} for p in skill_dirs]
    if d.bindings.handoffs:
        harness["handoffs"] = [
            {
                "target": h.ref.resource_id,
                "alias": h.alias,
                **({"description": h.description} if h.description else {}),
            }
            for h in d.bindings.handoffs
        ]
    (target / "harness.yaml").write_text(
        yaml.safe_dump(harness, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    runtime: dict[str, Any] = {"read_only": d.policy.read_only}
    if d.runtime.max_steps is not None:
        runtime["max_steps"] = d.runtime.max_steps
    if d.runtime.max_handoffs is not None:
        runtime["max_handoffs"] = d.runtime.max_handoffs
    (target / "runtime.yaml").write_text(
        yaml.safe_dump(runtime, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return target


def _skill_dirs(loaded: LoadedAgent) -> list[str]:
    """从 `Agent.skills` 反推 yaml 里的 `skills[].dir`（相对 `loaded.root`）。"""
    skills = loaded.agent.skills
    if skills is None:
        return []
    # `Agent.__post_init__` 已把 str / Path 归一化成 `SkillSource`
    directories = getattr(skills, "directories", ())
    out: list[str] = []
    for directory in directories:
        try:
            out.append(str(Path(directory).relative_to(loaded.root)))
        except ValueError:
            out.append(str(directory))
    return out


def load_agent(
    directory: Path | str,
    *,
    resolver: ToolResolver | None = None,
) -> LoadedAgent:
    """加载**一个** agent 及其 handoff 闭包。

    与 `load_all()` 的区别：
    - 只解析 `directory` 自己 + 它 handoff 需要的那几个（不碰无关目录）
    - 兄弟目录里的坏 yaml **不会**传染（只有 `directory` 自己的错误才报）
    """
    directory_path = Path(directory).resolve()
    if not (directory_path / "harness.yaml").is_file():
        raise HarnessError(f"{directory_path} is not an agent directory (no harness.yaml)")

    index = _scan_index(directory_path.parent)
    broken = index.broken.get(directory_path)
    if broken is not None:
        raise HarnessError(f"{directory_path}: {broken}")

    resolver = resolver or DefaultToolResolver()
    return _load_one(
        directory_path,
        index=index,
        resolver=resolver,
        cache={},
        stack=(),
    )
