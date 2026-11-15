"""Harness 差异：两个 `AgentDefinition` 的字段级对比。

用于 RSI 的两处：

1. **归因**：知道「这一版改了什么」才能判断「指标变化归功于谁」——
   见 [[evaluation/bounds]] 的三态判定（只有 mutable 变才允许 accept）。
2. **报告**：`Report.render()` 把差异贴在对比结果旁边。

字段路径用点号（`bindings.tools` / `runtime.max_steps`），与文档里的
`HarnessBounds.mutable` 键一致。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sec.agent.definition import AgentDefinition


__all__ = ["FieldChange", "HarnessDiff", "diff"]


@dataclass(frozen=True, slots=True)
class FieldChange:
    """一个字段的变化（`before` / `after` 是紧凑字符串，便于报告展示）。"""

    field: str
    before: str
    after: str

    def __str__(self) -> str:
        return f"{self.field}: {_short(self.before)} → {_short(self.after)}"


@dataclass(frozen=True, slots=True)
class HarnessDiff:
    """两份定义的差异。"""

    changes: tuple[FieldChange, ...] = ()

    @property
    def empty(self) -> bool:
        return not self.changes

    @property
    def fields(self) -> tuple[str, ...]:
        """> 只关心路径（`bounds` 判定用）。"""
        return tuple(c.field for c in self.changes)

    def render(self) -> str:
        if self.empty:
            return "(no changes)"
        return "\n".join(f"  {c}" for c in self.changes)


def _short(value: str, limit: int = 48) -> str:
    """单行化 + 截断（instructions 可能很长）。"""
    flat = " ".join(value.split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _fields(definition: AgentDefinition) -> dict[str, str]:
    """把定义摊平成 `字段路径 → 可读值`。

    只包含**声明性**字段（不含 `schema_version` / `id`——它们不是「改了什么」）。
    """
    b = definition.bindings
    return {
        "description": definition.description,
        "instructions": definition.instructions,
        "bindings.tools": str([(x.alias, str(x.ref), x.description or "") for x in b.tools]),
        "bindings.skills": str([(x.alias, x.load_mode) for x in b.skills]),
        "bindings.knowledge": str([(x.ref.resource_id, x.top_k) for x in b.knowledge]),
        "bindings.handoffs": str([(x.alias, x.ref.resource_id, x.description) for x in b.handoffs]),
        "as_subagent": str(definition.as_subagent),
        "policy.memory": str(definition.policy.memory),
        "policy.read_only": str(definition.policy.read_only),
        "runtime.max_steps": str(definition.runtime.max_steps),
        "runtime.max_handoffs": str(definition.runtime.max_handoffs),
        "runtime.compaction": str(definition.runtime.compaction),
    }


def diff(a: AgentDefinition, b: AgentDefinition) -> HarnessDiff:
    """比较两份定义。

    `a` = baseline，`b` = candidate。
    """
    left, right = _fields(a), _fields(b)
    changes = tuple(
        FieldChange(field=key, before=left[key], after=right[key])
        for key in left
        if left[key] != right[key]
    )
    return HarnessDiff(changes=changes)
