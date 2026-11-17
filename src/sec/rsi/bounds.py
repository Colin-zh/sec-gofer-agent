"""RSI 实验边界：可以自动改哪些字段。

一条判据：

> 改了这个字段，能否用「同一批 case + 同一套指标」可靠判定好坏？

三层结构：

```
MetaBounds    谁都不可调（改它 = 改考卷 / 关护栏）
EvalConfig    人定，一次评估内锁定（扰动 / 采样 / 阈值）——在 `evaluation/eval_config.py`
HarnessBounds RSI 的实验空间（mutable + pinned + stage）
```

**字段名从 `harness.diff.FIELD_PATHS` 取，不再手抄字符串**。以前 `bounds.py` 和
`harness/diff.py` 各写一份，改一边忘另一边会让 `check_diff` 永远返回「只有 pinned
变了」——RSI 静默停摆，且看起来像正常行为。现在 `HarnessBounds.__post_init__` 会
直接拒绝未知字段名。

设计讨论见 docs/notes/SecGoferAgent/rsi/bounds.md。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from sec.harness.diff import FIELD_PATHS

__all__ = [
    "ALWAYS_PINNED",
    "DEFAULT_MUTABLE",
    "DEFAULT_PINNED",
    "DiffVerdict",
    "HarnessBounds",
    "check_diff",
]


CostClass = Literal["none", "budget", "quality_tradeoff", "retrieval", "index_rebuild"]

# 阶段 1：免费（改 prompt / 工具描述 / 技能 / 拓扑）
_STAGE_1: dict[str, CostClass] = {
    "description": "none",
    "instructions": "none",
    "bindings.tools": "none",
    "bindings.skills": "none",
    "bindings.handoffs": "none",
    "policy.read_only": "none",
}

# 阶段 2：需要 CostProfile 守门
_STAGE_2: dict[str, CostClass] = {
    "bindings.knowledge": "retrieval",
    "runtime.max_steps": "budget",
    "runtime.max_handoffs": "budget",
}

# 阶段 3：需要评估侧支持方差
_STAGE_3: dict[str, CostClass] = {
    "runtime.compaction": "none",
}

DEFAULT_MUTABLE: dict[str, CostClass] = {**_STAGE_1, **_STAGE_2, **_STAGE_3}

DEFAULT_PINNED: frozenset[str] = frozenset({"policy.memory"})

# **永久**不可配：连覆盖开关都不给（reward hacking 的入口）。
# 这几个不是 harness 字段，而是「考卷的组成部分」。
ALWAYS_PINNED: frozenset[str] = frozenset({"guardrails", "judge_model", "dataset", "metric_logic"})

# `cost_class` 允许出现的最小 stage
_MIN_STAGE: dict[CostClass, int] = {
    "none": 1,
    "retrieval": 2,
    "budget": 2,
    "quality_tradeoff": 2,
    "index_rebuild": 3,
}


@dataclass(frozen=True, slots=True)
class HarnessBounds:
    """RSI 的实验边界。默认值 = 「安全且有效」的最小集合。"""

    mutable: dict[str, CostClass] = field(default_factory=lambda: dict(DEFAULT_MUTABLE))
    pinned: frozenset[str] = DEFAULT_PINNED
    stage: int = 1

    def __post_init__(self) -> None:
        if self.stage not in (1, 2, 3):
            raise ValueError("HarnessBounds.stage must be 1, 2 or 3")
        blocked = self.pinned & ALWAYS_PINNED
        if blocked:
            raise ValueError(f"cannot unpin {sorted(blocked)}: always pinned")
        # 字段名必须真实存在——拼错会让该字段「永远不可改」而不是报错
        unknown_mutable = sorted(set(self.mutable) - set(FIELD_PATHS))
        if unknown_mutable:
            raise ValueError(
                f"unknown mutable fields {unknown_mutable}; legal paths are {sorted(FIELD_PATHS)}"
            )
        unknown_pinned = sorted(set(self.pinned) - set(FIELD_PATHS) - ALWAYS_PINNED)
        if unknown_pinned:
            raise ValueError(f"unknown pinned fields {unknown_pinned}")

    def allows(self, field_name: str) -> bool:
        if field_name in ALWAYS_PINNED or field_name in self.pinned:
            return False
        cost_class = self.mutable.get(field_name)
        if cost_class is None:
            return False
        return self.stage >= _MIN_STAGE[cost_class]


@dataclass(frozen=True, slots=True)
class DiffVerdict:
    """两版定义的改动是否可以进搜索。"""

    accepted: bool
    reason: str


def check_diff(
    changed_fields: tuple[str, ...] | list[str],
    *,
    bounds: HarnessBounds,
    meta_touched: bool = False,
) -> DiffVerdict:
    """三态判定：只有 mutable 变化才允许 accept。

    | 情况 | 结果 |
    | --- | --- |
    | 碰到 `MetaBounds` | 拒绝 |
    | 只有 pinned 变化 | 拒绝（不是优化目标） |
    | mutable + pinned 混改 | 拒绝（归因不清） |
    | 纯 mutable | 接受 |
    """
    if meta_touched:
        return DiffVerdict(False, "meta boundary touched (case/expected/metric logic/judge)")
    fields = tuple(changed_fields)
    if not fields:
        return DiffVerdict(False, "no changes")
    allowed = [f for f in fields if bounds.allows(f)]
    if not allowed:
        return DiffVerdict(False, f"only pinned fields changed: {sorted(fields)}")
    if len(allowed) != len(fields):
        blocked = sorted(f for f in fields if f not in allowed)
        return DiffVerdict(False, f"attribution ambiguous: pinned {blocked} mixed with mutable")
    return DiffVerdict(True, f"mutable only: {sorted(fields)}")
