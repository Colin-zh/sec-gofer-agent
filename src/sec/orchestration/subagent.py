"""子 Agent 当工具：控制权留在父 Agent。

父调用 → 子 `run()`（**独立 session**）→ 返回文本 → 父继续推理。

与 [[runtime/handoff]] 本质相反：那边是控制权转移（父退出），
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
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from sec.observability.tracing import span
from sec.runtime.signals import ApprovalSignal
from sec.tools.executor import current_tool_context
from sec.tools.tool import Tool

if TYPE_CHECKING:  # 避免 orchestration ↔ agent 顶层循环
    from sec.agent.agent import Agent
    from sec.agent.bindings import ToolBinding
    from sec.agent.definition import SubagentProfile
    from sec.cognition.api import Cognition
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider
    from sec.runtime.runner import RunResult
    from sec.storage.session_store import SessionStore

type OutputExtractor = Callable[["RunResult"], str]
"""子 Agent 的结果怎么压成给父看的一段文本。"""


def _default_extract(result: RunResult) -> str:
    """默认取子 Agent 的最终回答（不含工具轨迹——那是它的内部过程）。

    **`result.final` 可能是空的**：子 run 跑满 `max_turns`（`stop_reason=max_steps`）
    时，最后一条 assistant 是 `tool_use`，`text` 为 `""`。直接返回它就是
    **把空字符串给父 agent** —— 父看到的工具结果是一片空白，等于子 agent 白跑了
    （实测：`analyst` 步数用尽 → `output: ""` → 父 agent 只能瞎猜）。

    所以退一步拿「最后一条**有正文**的 assistant」；一条都没有就给一个
    可解释的占位串（父 agent 能据此知道「子没结论」，而不是以为「子说没事」）。
    """
    final_text = (getattr(result.final, "text", "") or "").strip() if result.final else ""
    if final_text:
        return final_text

    for message in reversed(result.messages):
        if getattr(message, "role", "") != "assistant":
            continue
        text = (getattr(message, "text", "") or "").strip()
        if text:
            return text

    reason = getattr(result.final, "stop_reason", "") if result.final else ""
    if reason == "max_steps":
        return f"（子 Agent 在 {len(result.messages)} 条消息后用尽步数，没有给出最终结论）"
    return "（子 Agent 未返回内容）"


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
    # 子 run 的 session id 缓存：审批挂起后父 resume 时复用（keyed by 父 tool_use_id）。
    # 父 run 挂起→审批→resume 过程中，同一个 as_tool 实例会被复用（server 的
    # agent_for 有缓存），所以这个 dict 能跨两次 delegate 调用保留子 session id。
    sub_sessions: dict[str, str] = {}

    def _enabled() -> bool:
        return is_enabled() if callable(is_enabled) else is_enabled

    async def delegate(task: str) -> str:
        """委托给子 Agent。"""
        if not _enabled():
            raise RuntimeError(f"subagent {agent.name!r} is currently disabled")
        ctx = current_tool_context()
        parent_tool_id = getattr(ctx, "tool_use_id", "") or ""
        bus = getattr(ctx, "bus", None)
        # **保存父 session 的 bus context**：子 run 里 `run()` 会 `set_context(子 session)`
        # 覆盖它，子 run 结束后不恢复。这里存一份，子 run 返回后还原 —— 否则父的
        # `dispatch_tools` 处理 `ApprovalSignal` 时读到的是子 session（实测）。
        parent_context = getattr(bus, "context", None) if bus is not None else None
        # 子 run 的会话归属：用于会话列表里**隐藏子 run**（它们是委派的内部实现）。
        parent_session_id = (
            getattr(getattr(parent_context, "session", None), "id", None)
            if parent_context is not None
            else None
        )
        # **审批后 resume**：上一次这里命中 HITL 时存了子 session id，现在续跑它。
        resume_session_id = sub_sessions.pop(parent_tool_id, None)
        # `max_turns` 走 `Settings.max_steps`（`Agent.run` 不单独收这个参数）：
        # `Settings` 是 frozen dataclass，`replace` 出一个副本，不影响父。
        child_settings = (
            replace(settings, max_steps=max_turns) if max_turns is not None else settings
        )
        # **子 run 单独一棵 trace 树**（`tracing` 在每个 `agent_start` 换新 `trace_id`），
        # 所以父树里看不到它的 llm/tool 细节。这里补一个 span 把**委托这一步**
        # 本身记下来，并留下 `sub_session` 让前端能指到子 run 的 trace。
        async with span(
            f"agent:{agent.name}",
            kind="tool",
            subagent=agent.name,
            task=task[:200],
        ) as sp:
            result = await agent.run(
                task,
                settings=child_settings,
                cognition=cognition,
                provider=provider,
                user_id=user_id,
                parent_session_id=parent_session_id,
                store=store,
                session_id=resume_session_id,
                resume_turn=resume_session_id is not None,
                # 父取消 → 子停；父的 bus 让子调用进同一份 metrics/tracing
                cancel=getattr(ctx, "cancel", None),
                bus=bus,
            )
            # 还原父 session 的 bus context（子 run 会覆盖它）
            if bus is not None and parent_context is not None:
                bus.set_context(parent_context)
            if result.approval_pending:
                # 子 run 命中 HITL：把它的 pending 上抛给父 run（父委派工具挂起，
                # 主会话可见、可审批），而不是返回一个「子未返回内容」的占位串。
                sub_sessions[parent_tool_id] = result.session_id or ""
                raise ApprovalSignal(
                    result.session_id or "",
                    agent.name,
                    tuple(result.pending_approval),
                )
            output = extract(result)
            if sp is not None:
                # **退出时才知道的 attrs**（子 run 结束才有 session id / 步数）
                sp.attrs["sub_session"] = result.session_id or ""
                sp.attrs["steps"] = len(result.messages)
                sp.attrs["output"] = output[:200]
            return output

    return Tool.from_callable(
        delegate,
        name=tool_name,
        description=tool_description,
        read_only=read_only,
        # **委派不是破坏性操作**：`read_only=False` 是为了串行执行（抛 ApprovalSignal），
        # 但 `destructive` 必须是 False，否则审批护栏会把「委派这一步」也拦下来——
        # 子 run 还没跑，审批就卡在父的 investigate 工具上了（实测）。
        destructive=False,
    )


# ─────────────────────────────────────────────────────────────────────────────
# 声明式装配：`ref: agent:<id>` → `as_tool`
# ─────────────────────────────────────────────────────────────────────────────

#: 声明 `as_subagent.read_only=true` 时禁止绑定的工具。
#: `bash` 理论上也能只读用（`ls`），但**无法静态判断**——保守算作写。
_WRITE_TOOLS = frozenset({"edit", "write", "bash"})

#: 子 agent 嵌套深度上限。
#: **不是 `runtime.max_steps`**——那是单次 run 的步数；这里是「A 调 B、B 调 C」的层数。
#: 不做静态环检测（A 问 B、B 反问 A 澄清是合法场景），用运行期深度兜底。
SUBAGENT_MAX_DEPTH = 4


@dataclass(frozen=True, slots=True)
class ResolvedSubagent:
    """`ref: agent:<id>` 的解析结果：**实例** + 它自己声明的**契约**。"""

    agent: Agent
    profile: SubagentProfile


def expand_agent_refs(
    bindings: tuple[ToolBinding, ...],
    resolve: Callable[[str], ResolvedSubagent | None],
    *,
    settings: Settings,
    provider: ModelProvider | None = None,
    cognition: Cognition | None = None,
    user_id: str = "local",
    store: SessionStore | None = None,
    owner: str = "",
    depth: int = 0,
) -> tuple[Tool, ...]:
    """把 `ref: agent:<id>` 的 `ToolBinding` 展开成 `as_tool` 的 `Tool` 列表。

    和 `as_tool` 分工：`as_tool` 负责包，这里负责**从绑定里找出哪些要包**、
    **校验契约**、**防环**。调用方（持有 `Settings`/provider 的那一层，如
    server 的 `agent_factory`）只需提供一个「按 id 拿到实例」的回调。

    Args:
        bindings: 一个 Agent 的全部工具绑定；非 `agent:` 的被忽略。
        resolve: `id → ResolvedSubagent`；返回 `None` 表示目标不存在。
        settings: 子 run 的配置。
        cognition: 子 Agent 是否共享记忆/知识。默认 `None` = 不共享。
        user_id: 子 run 的租户。
        store: 子 run 的 session 存储。
        owner: 当前装配的 agent id，用于**自我引用**检测。
        depth: 嵌套层数（递归装配时由调用方累加）。

    Raises:
        ValueError: 目标不存在 / 自我引用 / 超出深度 / `read_only` 声明不实。
    """
    if depth > SUBAGENT_MAX_DEPTH:
        raise ValueError(
            "subagent nesting deeper than "
            f"{SUBAGENT_MAX_DEPTH} (at {owner or '?'}) — check for a reference cycle"
        )

    tools: list[Tool] = []
    for binding in bindings:
        if binding.ref.namespace != "agent":
            continue
        target = binding.ref.resource_id
        if owner and target == owner:
            raise ValueError(
                f"agent {owner!r} cannot reference itself as a subagent "
                f"(tools['{binding.alias}'] -> agent:{target})"
            )
        resolved = resolve(target)
        if resolved is None:
            raise ValueError(
                f"subagent {target!r} not found (tools['{binding.alias}'] -> agent:{target})"
            )
        if resolved.profile.read_only:
            _assert_read_only(resolved.agent, target)
        tools.append(
            as_tool(
                resolved.agent,
                settings=settings,
                name=binding.alias,
                # **调用方的描述优先**：决定模型何时委托的是 A 的判断，
                # 不是 B 的自我介绍。`None` 时 `as_tool` 回落到 `agent.description`。
                description=binding.description,
                max_turns=resolved.profile.max_turns,
                provider=provider,
                cognition=cognition,
                user_id=user_id,
                store=store,
                read_only=resolved.profile.read_only,
            )
        )
    return tuple(tools)


def _assert_read_only(agent: Agent, target: str) -> None:
    """`read_only=True` 是**声明 + 强制校验**，不是信任。

    否则父 loop 会对它 `asyncio.gather` 并行执行——两个都在写文件的子 run 同时跑。
    """
    offenders = sorted(
        tool.spec.name for tool in agent.registry().tools if tool.spec.name in _WRITE_TOOLS
    )
    if offenders:
        raise ValueError(
            f"subagent {target!r} declares as_subagent.read_only=true "
            f"but binds write-capable tools: {offenders}"
        )
