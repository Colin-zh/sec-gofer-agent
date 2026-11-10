"""交接工具的生成（**运行时侧**）。

住在 runtime 而不是 orchestration 的原因：`runtime/assembly.py` 需要生成
`transfer_to_*` 工具，而 runtime 是底层、orchestration 是上层——工具生成器
放这里，方向才是 `orchestration → runtime`。

本模块只依赖 `tools` + `runtime/signals`；`Agent` 仅在类型检查期引用。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sec.runtime.signals import HandoffRequest, HandoffSignal
from sec.tools.executor import ToolContext
from sec.tools.tool import Tool, ToolAnnotations, ToolSpec

if TYPE_CHECKING:
    from sec.agent.agent import Agent
    from sec.messages.content import ToolResultContent


__all__ = ["handoff_tool", "handoff_tool_name", "handoff_tools"]


def handoff_tool_name(agent_name: str) -> str:
    """`billing` → `transfer_to_billing`。"""
    return f"transfer_to_{agent_name}"


class _HandoffExecutor:
    """交接工具的执行器：不求值，只抛信号。"""

    def __init__(self, from_agent: str, target: Agent) -> None:
        self._from_agent = from_agent
        self._target = target

    async def run(self, arguments: dict[str, Any], context: ToolContext) -> ToolResultContent:
        task = str(arguments.get("task") or "").strip()
        if not task:
            raise ValueError("handoff task must not be empty")
        raise HandoffSignal(
            HandoffRequest(
                target=self._target,
                task=task,
                from_agent=self._from_agent,
                tool_use_id=context.tool_use_id or "",
            )
        )


def handoff_tool(
    source: str,
    target: Agent,
    *,
    name: str | None = None,
    description: str | None = None,
) -> Tool:
    """生成「把对话交给 target」的工具。

    Args:
        source: 当前 Agent 的名字（写进 `HandoffRequest.from_agent`，供审计）。
        target: 交接目标。
        name: 工具名，默认 `transfer_to_<target.name>`。
        description: 模型靠这句话决定要不要转——写清「什么时候该转」比写
            「它很厉害」有用。

    Note:
        `read_only=False` 是刻意的：`loop` 会并行执行只读工具，
        交接在并行批次里抛出会打断同批其他工具。
    """
    spec = ToolSpec(
        name=name or handoff_tool_name(target.name),
        description=description
        or f"把对话交给 {target.name} 处理。"
        + (f"{target.description}" if target.description else ""),
        parameters={
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "交给对方的说明：用户要做什么、你已经查到什么",
                }
            },
            "required": ["task"],
        },
    )
    return Tool(
        spec=spec,
        executor=_HandoffExecutor(source, target),
        annotations=ToolAnnotations(
            read_only=False,
            destructive=False,
            idempotent=False,
            open_world=True,
        ),
    )


def handoff_tools(agent: Agent) -> tuple[Tool, ...]:
    """为一个 Agent 的 `handoffs` 生成全部交接工具（`Agent.registry()` 调用）。

    放在 runtime 而不是 orchestration：`Agent.registry()` 需要它，
    而 agent 是上层、runtime 是下层——方向必须向下。
    """
    return tuple(handoff_tool(agent.name, target) for target in agent.handoffs)
