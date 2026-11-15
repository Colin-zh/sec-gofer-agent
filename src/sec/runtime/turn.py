"""`Turn`：一次 `run_loop` 的运行时 harness 投影。

**为什么需要它**：交接/续跑时 runner 要在多次 `run_loop` 之间保存「当前是谁」。
散着放 `registry` / `prompt` / `task` / `user_appended` 四个变量，靠人记得
在每个分支同步——历史上漏同步已经出过 bug。

`Turn` 把「agent 的运行时投影」收成一个不可变值：

| 来源 | 构造 |
| --- | --- |
| 编程式 `Agent` | `runner` 直接用 `registry` + `instructions` |
| 声明式 `AgentDefinition` | `Turn.from_assembled(assemble(definition, ...))` |

两者最终都是同一个类型，交接时只改 `Turn` 一个对象。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sec.runtime.assembly import AssembledRun
    from sec.runtime.signals import HandoffRequest
    from sec.tools.registry import ToolRegistry


__all__ = ["Turn"]


@dataclass(frozen=True, slots=True)
class Turn:
    """当前这一轮「是谁、要干什么」。"""

    registry: ToolRegistry
    prompt: str
    task: str
    name: str = ""
    """当前 agent 名。交接时换成目标名 —— trace 的 turn span 用它记「这段是谁在跑」。"""
    user_appended: bool = False
    """runner 是否已经往 session 写了 user 消息（交接说明 / 拒绝说明）。

    为 `True` 时 `run_loop` 不能再追加，否则同一个请求进会话两次。
    """

    corpora: tuple[str, ...] = ()
    """本次 run 的知识库范围（`AssembledRun.corpora` 或显式 `run(corpora=)`）。"""

    skill_pins: Mapping[str, str] = None  # type: ignore[assignment]
    """技能 → revision（声明式路径才有；编程式为空）。"""

    def __post_init__(self) -> None:
        if self.skill_pins is None:
            object.__setattr__(self, "skill_pins", {})

    @classmethod
    def from_assembled(
        cls,
        assembled: AssembledRun,
        task: str,
        *,
        user_appended: bool = False,
        corpora: tuple[str, ...] | None = None,
    ) -> Turn:
        """从 `AssembledRun`（声明式路径）构造。"""
        return cls(
            registry=assembled.registry,
            prompt=assembled.instructions,
            task=task,
            user_appended=user_appended,
            corpora=corpora if corpora is not None else assembled.corpora,
        )

    def hand_off(self, request: HandoffRequest) -> Turn:
        """换 agent：用目标自己的 registry（**不继承**父的工具）与 instructions。"""
        target = request.target
        return replace(
            self,
            registry=target.registry(),
            prompt=target.instructions,
            task=request.task,
            name=target.name,
            user_appended=True,
            # 交接目标的语料范围由它自己决定；编程式 Agent 没有这个概念，清空
            corpora=(),
        )

    def reject(self, text: str) -> Turn:
        """拒绝交接：留在当前 agent，把纠正说明作为新任务。"""
        return replace(self, task=text, user_appended=True)

    def with_task(self, task: str, *, user_appended: bool = False) -> Turn:
        """续跑/自愈：换任务文本，其余不变。"""
        return replace(self, task=task, user_appended=user_appended)


# 供类型检查引用（运行时不导入，避免循环）
_ = Any
