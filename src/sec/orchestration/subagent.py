"""子 Agent 当工具：控制权留在父 Agent。

父调用 → 子 `run()`（**独立 session**）→ 返回文本 → 父继续推理。

与 [[orchestration/handoff]] 本质相反：那边是控制权转移（父退出），
这里是委托并回收（父拿结果继续）。两者的详细对照见 [[orchestration/编排总览]]。

    researcher = Agent(name="researcher", instructions="查资料。", read_only=True)
    writer = Agent(
        name="writer",
        instructions="需要资料时调 researcher。",
        tools=(as_tool(researcher, settings=settings, max_turns=5),),
    )
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from sec.tools.executor import current_tool_context
from sec.tools.tool import Tool

if TYPE_CHECKING:  # 避免 orchestration ↔ agent 顶层循环
    from sec.agent.agent import Agent
    from sec.cognition.api import Cognition
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.runtime.runner import RunResult
    from sec.storage.session_store import SessionStore

type OutputExtractor = Callable[["RunResult"], str]
"""子 Agent 的结果怎么压成给父看的一段文本。"""


def _default_extract(result: RunResult) -> str:
    """默认取子 Agent 的最终回答（不含工具轨迹——那是它的内部过程）。"""
    if result.final is None:
        return "（子 Agent 未返回内容）"
    return result.final.text


def as_tool(
    agent: Agent,
    *,
    settings: Settings,
    name: str | None = None,
    description: str | None = None,
    max_turns: int | None = None,
    output_extractor: OutputExtractor | None = None,
    is_enabled: bool | Callable[[], bool] = True,
    cognition: Cognition | None = None,
    provider: ModelProvider | None = None,
    user_id: str = "local",
    store: SessionStore | None = None,
    read_only: bool = False,
) -> Tool:
    """把一个 `Agent` 包成 `Tool`。

    Args:
        agent: 子 Agent（用它的 `registry()`，**不继承父的工具**）。
        settings: 子 run 的配置（模型、`max_steps` 默认值等）。
        name: 工具名，默认 `agent.name`。
        description: 工具描述，默认 `agent.description`；都没有时给一句通用说明。
            模型靠这句话决定要不要委托——**写清「做什么」比写「它很厉害」有用**。
        max_turns: 子 run 的最大步数；`None` 用 `settings.max_steps`。
            独立于父的 `max_steps`（子的复杂度与父无关）。
        output_extractor: 子结果 → 文本。默认取 `result.final.text`。
        is_enabled: 运行时开关（bool 或 callable）。**只拦执行、不从 schema 移除**
            （模型仍看得到工具，调用时拿到错误）——按租户隐藏应在上层过滤 `tools`。
        cognition: 子 Agent 是否共享记忆/知识。默认 `None` = 不共享（子只做任务）。
        provider: 子 run 用的模型。默认 `None` = 按 `settings` 新建。
            给子 Agent 单独指定模型（便宜模型做检索）时用；调用方需自己 `aclose()`。
        user_id: 子 run 的用户身份（记忆 scope / 会话归属）。
        store: 子 run 的会话存储。`None` 时按 `settings` 新建——**子 session 独立**。
        read_only: 标记这个委托为只读（`loop.py` 会并行执行只读工具）。

    Returns:
        `Tool`，放进 `Agent(tools=...)`。

    Raises:
        ValueError: `name` 为空。

    Note:
        子 run 与父**共享 `cancel` 和 `bus`**（父取消则子停；事件的 metrics/tracing
        能看到子的调用），但 **`RunResult.model_calls` 不含子调用**——成本归因的
        已知限制，见 [[orchestration/subagent]]。
    """
    # 延迟 import：orchestration 依赖 agent/runner，顶层引入会让 `Agent.handoffs`
    # 在 P4-3b 生成 handoff 工具时形成循环。
    from sec.agent.agent import Agent as _Agent

    if not isinstance(agent, _Agent):
        raise TypeError(f"as_tool expects an Agent, got {type(agent).__name__}")

    tool_name = (name or agent.name).strip()
    if not tool_name:
        raise ValueError("subagent tool name must not be empty")
    tool_description = (
        description
        or agent.description
        or f"把任务委托给 {agent.name} 这个子 Agent，返回它的结论。"
    )
    extract = output_extractor or _default_extract

    def _enabled() -> bool:
        return is_enabled() if callable(is_enabled) else is_enabled

    async def delegate(task: str) -> str:
        """委托给子 Agent。"""
        if not _enabled():
            raise RuntimeError(f"subagent {agent.name!r} is currently disabled")
        ctx = current_tool_context()
        # `max_turns` 走 `Settings.max_steps`（`Agent.run` 不单独收这个参数）：
        # `Settings` 是 frozen dataclass，`replace` 出一个副本，不影响父。
        child_settings = (
            replace(settings, max_steps=max_turns) if max_turns is not None else settings
        )
        result = await agent.run(
            task,
            settings=child_settings,
            cognition=cognition,
            provider=provider,
            user_id=user_id,
            store=store,
            # 父取消 → 子停；父的 bus 让子调用进同一份 metrics/tracing
            cancel=getattr(ctx, "cancel", None),
            bus=getattr(ctx, "bus", None),
        )
        return extract(result)

    return Tool.from_callable(
        delegate, name=tool_name, description=tool_description, read_only=read_only
    )
