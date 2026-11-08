"""Agent 资源绑定：声明「用哪些工具 / 技能 / 知识库 / 交接目标」。

**这是可序列化的引用，不是可执行对象。**

```python
AgentBindings(
    tools=(ToolBinding("t1", ResourceRef("builtin", "read"), "read"),),
    skills=(SkillBinding("s1", ResourceRef("skill", "code-review"), "code-review"),),
    knowledge=(KnowledgeBinding("k1", ResourceRef("corpus", "handbook")),),
)
```

实际解析发生在 `sec.runtime.assembly`：binding → 真实 Tool / 技能目录 / 检索过滤。
本模块只描述「选择」，不解析、不执行、不持有连接。

命名空间（`ResourceRef.namespace`）：

| namespace | resource_id 形式 | 解析方式 |
| --- | --- | --- |
| `builtin` | `read` | `tools/builtins` 里的内置工具 |
| `python` | `myapp.tools:review_file` | import 模块 + `module:qualname` |
| `mcp` | `filesystem:read_file` | MCP server 提供 |
| `http` | `billing:refund` | 平台注册的 HTTP 工具定义 |
| `skill` | `code-review` | 技能目录条目 |
| `corpus` | `handbook` | 知识库语料库（`corpora`） |
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

RevisionMode = Literal["exact", "latest_published"]
SkillLoadMode = Literal["on_demand", "preload"]
HandoffContextMode = Literal["summary", "selected", "full"]


@dataclass(frozen=True, slots=True)
class RevisionSelector:
    """版本选择：固定版本（exact）或最新已发布（latest_published）。

    `exact` 必须有非空 revision；`latest_published` 必须没有。
    禁止用 `None` 混合表示「最新 / 未指定 / 未解析」。
    """

    mode: RevisionMode = "latest_published"
    revision: str | None = None

    def __post_init__(self) -> None:
        if self.mode == "exact":
            if not self.revision or not self.revision.strip():
                raise ValueError("exact revision selector requires a nonempty revision")
        elif self.revision is not None:
            raise ValueError("latest_published revision selector must not carry a revision")


@dataclass(frozen=True, slots=True)
class ResourceRef:
    """稳定资源引用：`namespace + resource_id`。

    `namespace` 是资源目录（builtin / python / mcp / http / skill / corpus），
    **不是租户身份**——访问权由运行时的 scope 与仓库校验决定。
    """

    namespace: str
    resource_id: str
    version: RevisionSelector = field(default_factory=RevisionSelector)

    def __post_init__(self) -> None:
        if not self.namespace.strip():
            raise ValueError("ResourceRef.namespace must be nonempty")
        if not self.resource_id.strip():
            raise ValueError("ResourceRef.resource_id must be nonempty")

    def __str__(self) -> str:
        return f"{self.namespace}:{self.resource_id}"


def _validate_binding_id(binding_id: str) -> None:
    if not binding_id.strip():
        raise ValueError("binding_id must be nonempty")


def _validate_alias(alias: str) -> None:
    if not alias.strip():
        raise ValueError("binding alias must be nonempty")


@dataclass(frozen=True, slots=True)
class ToolBinding:
    """绑定一个工具；`alias` 是模型可见名字（可重命名资源）。"""

    binding_id: str
    ref: ResourceRef
    alias: str

    def __post_init__(self) -> None:
        _validate_binding_id(self.binding_id)
        _validate_alias(self.alias)


@dataclass(frozen=True, slots=True)
class SkillBinding:
    """绑定一个技能。

    `load_mode`：
    - `on_demand`（默认）→ 元数据进 prompt，模型调 `load_skill` 取正文
    - `preload` → 正文预注入（等价 `ProceduralContext.selected_skills`）
    """

    binding_id: str
    ref: ResourceRef
    alias: str
    load_mode: SkillLoadMode = "on_demand"

    def __post_init__(self) -> None:
        _validate_binding_id(self.binding_id)
        _validate_alias(self.alias)
        if self.load_mode not in ("on_demand", "preload"):
            raise ValueError(f"unsupported skill load_mode: {self.load_mode!r}")


@dataclass(frozen=True, slots=True)
class KnowledgeBinding:
    """绑定一个知识库语料库（→ 检索时的 `corpora`）。"""

    binding_id: str
    ref: ResourceRef
    top_k: int = 5

    def __post_init__(self) -> None:
        _validate_binding_id(self.binding_id)
        if self.top_k < 1:
            raise ValueError("knowledge top_k must be a positive integer")


@dataclass(frozen=True, slots=True)
class HandoffBinding:
    """绑定一个交接目标（按 `alias` 引用另一个 AgentDefinition）。"""

    binding_id: str
    ref: ResourceRef
    alias: str
    description: str = ""
    context_mode: HandoffContextMode = "summary"

    def __post_init__(self) -> None:
        _validate_binding_id(self.binding_id)
        _validate_alias(self.alias)
        if self.context_mode not in ("summary", "selected", "full"):
            raise ValueError(f"unsupported handoff context_mode: {self.context_mode!r}")


@dataclass(frozen=True, slots=True)
class AgentBindings:
    """一个 Agent 的全部资源选择。

    **结构校验**（构造时）：
    - `binding_id` 全局唯一
    - 工具 alias 与 handoff alias 共享同一命名空间，不得重名
    - 技能 alias 在技能目录内唯一
    """

    tools: tuple[ToolBinding, ...] = ()
    skills: tuple[SkillBinding, ...] = ()
    knowledge: tuple[KnowledgeBinding, ...] = ()
    handoffs: tuple[HandoffBinding, ...] = ()

    def __post_init__(self) -> None:
        ids = [b.binding_id for b in (*self.tools, *self.skills, *self.knowledge, *self.handoffs)]
        if len(set(ids)) != len(ids):
            raise ValueError("binding_id must be unique within an Agent")
        # 工具名与 handoff 名共享模型可见命名空间
        tool_names = [b.alias for b in self.tools] + [b.alias for b in self.handoffs]
        if len(set(tool_names)) != len(tool_names):
            raise ValueError("tool and handoff aliases share one namespace and must be unique")
        skill_names = [b.alias for b in self.skills]
        if len(set(skill_names)) != len(skill_names):
            raise ValueError("skill aliases must be unique")

    @property
    def empty(self) -> bool:
        return not (self.tools or self.skills or self.knowledge or self.handoffs)
