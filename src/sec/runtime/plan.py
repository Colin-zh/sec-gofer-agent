"""计划数据结构（纯数据，无策略）。

`Plan` / `PlanStep` 只表达「要做什么、谁依赖谁」，不包含任何规划算法。
规划逻辑属于应用层职责：应用可以调用模型生成 Plan，再逐步交给 Agent 执行。

见 docs/notes/SecGoferAgent/agent/plan.md。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class PlanStep:
    """一个计划步骤。"""

    id: str
    description: str  # 要做什么（自然语言，交给模型或代码）
    depends_on: tuple[str, ...] = ()  # 依赖的步骤 id（无依赖 = 可并行）
    agent: str | None = None  # 指定执行者（Agent.name）；None = 当前 Agent


@dataclass(frozen=True, slots=True)
class Plan:
    """一组带依赖关系的步骤。"""

    steps: tuple[PlanStep, ...] = field(default_factory=tuple)

    def ready(self, completed: frozenset[str]) -> tuple[PlanStep, ...]:
        """依赖均已完成的步骤（可并行执行）。"""
        return tuple(
            step
            for step in self.steps
            if step.id not in completed and all(dep in completed for dep in step.depends_on)
        )

    def is_complete(self, completed: frozenset[str]) -> bool:
        return all(step.id in completed for step in self.steps)
