"""AgentDefinition：Agent 的**可序列化**领域定义。

与 `sec.agent.Agent`（编程式，持有可执行 `Tool`）的区别：

| | `Agent` | `AgentDefinition` |
| --- | --- | --- |
| 持有 | 真实 `Tool` 实例（含 executor） | 只有引用（`AgentBindings`） |
| 可序列化 | ❌（含函数） | ✅（纯数据） |
| 生命周期 | 进程内 | 可存 DB / YAML，跨重启 |

```python
definition = AgentDefinition(
    id="reviewer-1",
    name="reviewer",
    instructions="你是资深代码审查员。",
    bindings=AgentBindings(
        tools=(ToolBinding("t1", ResourceRef("builtin", "read"), "read"),),
        skills=(SkillBinding("s1", ResourceRef("skill", "code-review"), "code-review"),),
    ),
)

# 交给 runtime 装配成可运行对象
agent = await assemble(definition, resolver=DefaultToolResolver())
```

**不含**：provider / 连接池 / 已加载的技能正文 / 解析后的 Tool 实例 / 本次运行状态。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal, NewType

from sec.agent.bindings import (
    AgentBindings,
    KnowledgeBinding,
    ResourceRef,
    SkillBinding,
    ToolBinding,
)

AgentId = NewType("AgentId", str)

_NAME_RE = re.compile(r"[a-zA-Z0-9_-]{1,64}")
_ModePolicy = Literal["inherit", "enabled", "disabled"]


def _validate_name(name: str) -> None:
    """名字进工具命名空间（handoff 的 `transfer_to_<name>`），限 ASCII 标识符。"""
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"agent name must match ^[a-zA-Z0-9_-]{{1,64}}$, got {name!r}")


def _validate_mode(value: str, field_name: str) -> None:
    if value not in ("inherit", "enabled", "disabled"):
        raise ValueError(f"unsupported {field_name}: {value!r}")


@dataclass(frozen=True, slots=True)
class MemoryUsePolicy:
    """记忆使用策略：能力请求（enabled）与收窄（disabled），都不授予权限。

    `inherit` = 采用宿主的默认值；宿主没有默认值时**关闭**。
    """

    read: _ModePolicy = "inherit"
    maintenance: _ModePolicy = "inherit"

    def __post_init__(self) -> None:
        _validate_mode(self.read, "memory.read")
        _validate_mode(self.maintenance, "memory.maintenance")


@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    """上下文压缩策略（`None` = 继承宿主默认）。"""

    threshold: int | None = None
    """估算 token 超过它就开始压缩。"""


@dataclass(frozen=True, slots=True)
class RuntimePolicy:
    """运行预算与策略 —— **属于 agent 的属性**，不是每次调用的参数。

    `None` = 继承宿主默认，与 `MemoryUsePolicy` 的 `inherit` 同构。

    优先级：`run(max_steps=)`（临时覆盖） > 本策略 > 宿主默认 > SDK 默认。
    """

    max_steps: int | None = None
    max_handoffs: int | None = None
    compaction: CompactionPolicy = field(default_factory=CompactionPolicy)

    def __post_init__(self) -> None:
        for name, value in (("max_steps", self.max_steps), ("max_handoffs", self.max_handoffs)):
            if value is not None and value < 0:
                raise ValueError(f"RuntimePolicy.{name} must be >= 0, got {value}")


@dataclass(frozen=True, slots=True)
class AgentPolicy:
    """Agent 的能力策略：记忆使用 + 工具面收窄。"""

    memory: MemoryUsePolicy = field(default_factory=MemoryUsePolicy)
    read_only: bool = False
    #: **精确指定**加载哪些内置工具。
    #:
    #: - `None`（默认）→ 按 `read_only` 走：`false` 全量 7 个，`true` 只读 4 个
    #: - `()` → **一个都不给**（纯协调者：只能靠委派/自定义工具）
    #: - `("ls", "read")` → 只给这两个
    #:
    #: 为什么需要它：`read_only` 只有两档，做不出「我完全不查、只派活」的
    #: 协调者 —— 实测模型拿到 `read` 就自己读了，子 agent 一次都不会被调。
    builtin_tools: tuple[str, ...] | None = None
    """只加载只读内置工具（read / ls / grep / find）。"""


@dataclass(frozen=True, slots=True)
class SubagentProfile:
    """别的 agent 通过 `ref: agent:<id>` 引用我时生效的**接口契约**。

    为什么不放在调用方：
    - `read_only` / `max_turns` 是「**我怎么被用**」，不是「我要用谁」。
      A、D、E 都引用 B 时只写一次，避免三份声明不一致。
    - 调用方无从校验（B 说只读但绑了 `write`？只有 B 自己知道）。

    `read_only=True` 是**声明 + 装配期强制校验**：`expand_agent_refs()` 会检查
    子 agent 的 registry 里有没有写类工具，有就报错——否则父 loop 会并行执行
    两个都在写文件的子 run。
    """

    read_only: bool = False
    max_turns: int | None = None

    def __post_init__(self) -> None:
        if self.max_turns is not None and self.max_turns < 1:
            raise ValueError(
                "SubagentProfile.max_turns must be >= 1 (got " + repr(self.max_turns) + ")"
            )


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """Agent 的可序列化定义：稳定身份 + 指令 + 资源绑定 + 策略。

    `schema_version` 是**序列化格式**版本，不是内容发布版本，也不是并发写版本。
    """

    id: AgentId
    name: str
    instructions: str
    description: str = ""
    bindings: AgentBindings = field(default_factory=AgentBindings)
    policy: AgentPolicy = field(default_factory=AgentPolicy)
    runtime: RuntimePolicy = field(default_factory=RuntimePolicy)
    #: **`None`（默认）= 不允许被 `ref: agent:` 引用。**
    #: 递归装配子 agent 是有代价的（它的 tools/skills/MCP 全要装、MCP 要连），
    #: 不能让任何一个 agent 都被意外拉起来。
    as_subagent: SubagentProfile | None = None
    schema_version: int = 1

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("AgentDefinition.id must be nonempty")
        _validate_name(self.name)
        if self.schema_version < 1:
            raise ValueError("schema_version must be a positive integer")

    # ---------- 便利构造（SDK 用户不必写完整 bindings）----------

    @classmethod
    def simple(
        cls,
        *,
        name: str,
        instructions: str,
        description: str = "",
        tools: tuple[str, ...] = (),
        skills: tuple[str, ...] = (),
        knowledge: tuple[str, ...] = (),
        agent_id: str | None = None,
    ) -> AgentDefinition:
        """用资源名快速构造：`tools=("read", "bash")`、`skills=("code-review",)`。

        内部生成稳定的 `binding_id`（`<kind>:<名称>`），alias 默认等于资源名。
        """
        return cls(
            id=AgentId(agent_id or name),
            name=name,
            instructions=instructions,
            description=description,
            bindings=AgentBindings(
                tools=tuple(ToolBinding(f"tool:{n}", ResourceRef("builtin", n), n) for n in tools),
                skills=tuple(
                    SkillBinding(f"skill:{n}", ResourceRef("skill", n), n) for n in skills
                ),
                knowledge=tuple(
                    KnowledgeBinding(f"knowledge:{n}", ResourceRef("corpus", n)) for n in knowledge
                ),
            ),
        )
