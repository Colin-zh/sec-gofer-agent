"""Harness 差异：两个 `AgentDefinition` 的字段级对比。

用于 RSI 的两处：

1. **归因**：知道「这一版改了什么」才能判断「指标变化归功于谁」——
   见 [[rsi/bounds]] 的三态判定（只有 mutable 变才允许 accept）。
2. **报告**：`Report.render()` 把差异贴在对比结果旁边。

**`FIELD_PATHS` 是字段名的唯一来源**：`[[rsi/bounds]]` 的 `mutable` 键从这里
取，不自己再抄一遍字符串。以前两处各写一份，改一边忘另一边会让 `check_diff`
永远返回「只有 pinned 变了」——RSI 静默停摆，且看起来像正常行为。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sec.agent.definition import AgentDefinition


__all__ = ["FIELD_PATHS", "FieldChange", "HarnessDiff", "diff"]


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


_ACCESSORS: dict[str, Callable[[AgentDefinition], str]] = {
    "description": lambda d: d.description,
    "instructions": lambda d: d.instructions,
    "bindings.tools": lambda d: str(
        [(x.alias, str(x.ref), x.description or "") for x in d.bindings.tools]
    ),
    "bindings.skills": lambda d: str([(x.alias, x.load_mode) for x in d.bindings.skills]),
    "bindings.knowledge": lambda d: str(
        [(x.ref.resource_id, x.top_k) for x in d.bindings.knowledge]
    ),
    "bindings.handoffs": lambda d: str(
        [(x.alias, x.ref.resource_id, x.description) for x in d.bindings.handoffs]
    ),
    "as_subagent": lambda d: str(d.as_subagent),
    "policy.memory": lambda d: str(d.policy.memory),
    "policy.read_only": lambda d: str(d.policy.read_only),
    "runtime.max_steps": lambda d: str(d.runtime.max_steps),
    "runtime.max_handoffs": lambda d: str(d.runtime.max_handoffs),
    "runtime.compaction": lambda d: str(d.runtime.compaction),
}

FIELD_PATHS: tuple[str, ...] = tuple(_ACCESSORS)
"""全部可 diff 的字段路径（`HarnessBounds` 的合法键集合）。"""


def _fields(definition: AgentDefinition) -> dict[str, str]:
    """把定义摊平成 `字段路径 → 可读值`。

    只包含**声明性**字段（不含 `schema_version` / `id`——它们不是「改了什么」）。
    """
    return {path: accessor(definition) for path, accessor in _ACCESSORS.items()}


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
