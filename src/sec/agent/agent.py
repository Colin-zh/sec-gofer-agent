"""Agent 名片：我是谁、我能做什么、我能转给谁。

`Agent` 只装**纯声明**（能写进 YAML 的东西），不含任何运行时配置：

- `model` / `max_steps` → `Settings`
- `memory` → `run()` 参数（基础设施，多 agent 共享）
- `user_id` / `session_id` / `bus` → `run()` 参数

详见 `docs/notes/SecGoferAgent/agent/agent.md`。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sec.agent.context import ContextManager
from sec.agent.hooks import EventBus
from sec.agent.runner import RunResult
from sec.agent.runner import run as runner_run
from sec.cognition.api import Memory
from sec.cognition.procedural import ProceduralContext
from sec.config.settings import Settings
from sec.llm.base import ModelProvider
from sec.storage.session_store import SessionStore
from sec.tools.registry import ToolRegistry
from sec.tools.tool import Tool

_NAME_RE = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def _validate_name(name: str) -> None:
    """名字进 handoff 工具名（`transfer_to_<name>`），因此限制为 ASCII 标识符。"""
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"agent name must match ^[a-zA-Z0-9_-]{{1,64}}$, got {name!r}")


def _validate_unique_handoff_names(agent: Agent) -> None:
    """只查重名（不查环）：重名会让 `transfer_to_<name>` 有歧义。"""
    seen = {agent.name}
    for target in agent.handoffs:
        if target.name in seen:
            raise ValueError(f"duplicate agent name in handoffs: {target.name!r}")
        seen.add(target.name)


@dataclass(frozen=True, slots=True)
class Agent:
    """Agent 名片：我是谁、我能做什么、我能转给谁。不含任何运行时配置。

    Example:
        agent = Agent(
            name="code-reviewer",
            instructions="你是资深代码审查员。",
            description="审查代码质量与安全问题的专家",
            tools=(ls, grep, read),
        )
        result = await agent.run("审查 loop.py", settings=settings, memory=memory)
    """

    name: str  # 唯一标识（handoff 工具名 / 进度标识）
    instructions: str  # system prompt
    description: str = ""  # 一句话能力描述（handoff 时给别的 agent 看）
    tools: tuple[Tool, ...] = ()  # 可执行工具（函数 / MCP / subagent 统一 Tool）
    handoffs: tuple[Agent, ...] = ()  # 可交接目标

    def __post_init__(self) -> None:
        _validate_name(self.name)
        _validate_unique_handoff_names(self)
        if self.handoffs:
            raise NotImplementedError("handoffs 待 P4-3 实现（loop 路由）")

    def registry(self, extra_tools: tuple[Tool, ...] = ()) -> ToolRegistry:
        """把 `tools` + `extra_tools` 组装成 registry（重名报错）。"""
        built = ToolRegistry()
        for tool in (*self.tools, *extra_tools):
            built.register(tool)
        return built

    async def run(
        self,
        task: str,
        *,
        # ---- 运行时：怎么跑（不属于名片）----
        settings: Settings,
        memory: Memory | None = None,
        bus: EventBus | None = None,
        user_id: str = "local",
        session_id: str | None = None,
        store: SessionStore | None = None,
        context_manager: ContextManager | None = None,
        provider: ModelProvider | None = None,
        extra_tools: tuple[Tool, ...] = (),
        procedural_context: ProceduralContext | None = None,
        memory_maintenance_threshold: int | None = None,
        procedural_maintenance_threshold: int | None = None,
        cancel: Any = None,
    ) -> RunResult:
        """组装 registry → 委托 runner.run（不实现执行循环）。

        `settings` 承载模型与 `max_steps`；`memory` 是共享基础设施；
        `user_id` 是唯一身份入口（会话归属 + 记忆 scope 派生）。
        """
        return await runner_run(
            settings,
            self.registry(extra_tools),
            self.instructions,
            task,
            bus=bus,
            provider=provider,
            session_id=session_id,
            store=store,
            context_manager=context_manager,
            memory=memory,
            procedural_context=procedural_context,
            user_id=user_id,
            memory_maintenance_threshold=memory_maintenance_threshold,
            procedural_maintenance_threshold=procedural_maintenance_threshold,
            cancel=cancel,
        )
