"""Agent 名片：我是谁、我能做什么、我能转给谁。

`Agent` 只装**纯声明**（能写进 YAML 的东西），不含任何运行时配置：

- `model` / `max_steps` → `Settings`
- `memory` → `run()` 参数（基础设施，多 agent 共享）
- `user_id` / `session_id` / `bus` → `run()` 参数

详见 `docs/notes/SecGoferAgent/agent/agent.md`。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sec.agent.definition import RuntimePolicy
from sec.cognition.api import Cognition
from sec.cognition.procedural import Procedural, ProceduralContext, SkillSource
from sec.config.settings import Settings
from sec.llm.base import ModelProvider
from sec.runtime.context import ContextManager
from sec.runtime.hooks import EventBus
from sec.runtime.mailbox import Mailbox
from sec.runtime.runner import RunResult
from sec.runtime.runner import run as runner_run
from sec.storage.session_store import SessionStore
from sec.tools.builtins import ALL_BUILTINS, READ_ONLY_BUILTINS, resolve_builtins
from sec.tools.builtins.skill import make_skill_resource_tool, make_skill_tool
from sec.tools.registry import ToolRegistry
from sec.tools.tool import Tool

_NAME_RE = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def _validate_name(name: str) -> None:
    """名字进 handoff 工具名（`transfer_to_<name>`），因此限制为 ASCII 标识符。"""
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"agent name must match ^[a-zA-Z0-9_-]{{1,64}}$, got {name!r}")


def _validate_handoffs(agent: Agent) -> None:
    """校验 handoff 目标：必须是 `Agent`（不是鸭子类型的包装）+ 名字不重复。

    **类型校验放在构造期**：`LoadedAgent` 有 `.name` 属性，鸭子类型能混进
    `handoffs`，直到 `registry()` 才因为缺 `.description` 崩——错误信息还指向
    `handoff_tool`，误导排查。
    """
    seen = {agent.name}
    for target in agent.handoffs:
        if not isinstance(target, Agent):
            hint = (
                "；从目录加载的请传 `loaded.agent`，不是 `loaded`"
                if type(target).__name__ == "LoadedAgent"
                else ""
            )
            raise TypeError(
                f"handoffs must contain Agent instances, got {type(target).__name__}{hint}"
            )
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
        result = await agent.run("审查 loop.py", settings=settings, cognition=cognition)
    """

    name: str  # 唯一标识（handoff 工具名 / 进度标识）
    instructions: str  # system prompt
    description: str = ""  # 一句话能力描述（handoff 时给别的 agent 看）
    tools: tuple[Tool, ...] = ()  # 自定义工具（函数 / MCP / subagent 统一 Tool）
    handoffs: tuple[Agent, ...] = ()  # 可交接目标
    # 内置工具默认全加载（read/ls/grep/find/bash/write/edit）。
    # read_only=True → 只加载只读的（read/ls/grep/find），适合只读场景。
    read_only: bool = False
    # builtin_tools=() → 一个内置工具都不给（纯协调者，只能派活）。
    builtin_tools: tuple[str, ...] | None = None
    # 技能目录（渐进式披露）：传路径就自动注册 load_skill / read_skill_file，
    # 并把技能目录注入 system prompt。不用再手写 make_skill_tool。
    skills: str | Path | SkillSource | None = None
    # 运行预算与策略。`run()` 没显式传 max_steps / max_handoffs 时用它。
    # 这是「agent 的完整定义」的一部分——同一个 Agent 在不同调用点不该有不同预算。
    runtime: RuntimePolicy = field(default_factory=RuntimePolicy)

    def __post_init__(self) -> None:
        _validate_name(self.name)
        if self.skills is not None and not isinstance(self.skills, SkillSource):
            object.__setattr__(self, "skills", SkillSource(directories=[Path(self.skills)]))
        _validate_handoffs(self)
        # handoffs 由 `registry()` 生成 transfer_to_<name> 工具（见 runtime/handoff_tools.py）

    def registry(self, extra_tools: tuple[Tool, ...] = ()) -> ToolRegistry:
        """组装 registry：内置工具 + `tools` + `extra_tools`（重名报错）。

        内置工具**默认全部加载**，不需要每次声明：
            Agent(name="coder", instructions="x")               # 7 个全给
            Agent(name="qa", instructions="x", read_only=True)  # 只给 read/ls/grep/find

        破坏性的 `bash` / `write` / `edit` 默认可用，但**护栏的审批闸门**会拦住
        （见 [[agent]] 决策 8）：默认能调 ≠ 默认能乱写。
        """
        if self.builtin_tools is not None:
            # **显式声明胜过批量语义**：`()` = 一个都不给。
            # 不在 ALL_BUILTINS 里的名字由 `resolve_builtins` 报错，别静默丢。
            names = self.builtin_tools
        else:
            names = READ_ONLY_BUILTINS if self.read_only else ALL_BUILTINS
        skill_tools: tuple[Tool, ...] = ()
        if self.skills is not None:
            assert isinstance(self.skills, SkillSource)  # __post_init__ 已归一化
            # 渐进式披露：元数据常驻，正文与资源按需加载
            skill_tools = (
                make_skill_tool(self.skills),
                make_skill_resource_tool(self.skills),
            )
        # 交接工具：每个 handoffs 目标一个 transfer_to_<name>
        handoff_tools_tuple: tuple[Tool, ...] = ()
        if self.handoffs:
            from sec.runtime.handoff_tools import handoff_tools

            handoff_tools_tuple = handoff_tools(self)

        built = ToolRegistry()
        for tool in (
            *resolve_builtins(names),
            *self.tools,
            *skill_tools,
            *handoff_tools_tuple,
            *extra_tools,
        ):
            built.register(tool)
        return built

    def _compose(self, cognition: Cognition | None) -> Cognition | None:
        """把 `skills=` 派生的 procedural 挂到 cognition 上（组件只有一个入口）。

        纯技能场景（没有记忆/知识）时 `cognition` 可以是 None——
        `attach_procedural` 会新建一个只含 procedural 的实例。
        """
        return Cognition.attach_procedural(cognition, self.procedural)

    @property
    def procedural(self) -> Procedural | None:
        """由 `skills` 派生的程序记忆门面（每 turn 注入技能目录）。"""
        if self.skills is None:
            return None
        assert isinstance(self.skills, SkillSource)
        return Procedural(skills=self.skills)

    async def run(
        self,
        task: str,
        *,
        # ---- 运行时：怎么跑（不属于名片）----
        settings: Settings,
        max_steps: int | None = None,
        max_handoffs: int | None = None,
        cognition: Cognition | None = None,
        bus: EventBus | None = None,
        user_id: str = "local",
        parent_session_id: str | None = None,
        corpora: tuple[str, ...] | None = None,
        session_id: str | None = None,
        store: SessionStore | None = None,
        context_manager: ContextManager | None = None,
        provider: ModelProvider | None = None,
        extra_tools: tuple[Tool, ...] = (),
        user_messages: AsyncIterator[str] | None = None,
        follow_ups: AsyncIterator[str] | None = None,
        mailbox: Mailbox | None = None,
        procedural_context: ProceduralContext | None = None,
        memory_maintenance_threshold: int | None = None,
        memory_maintenance_batch: int | None = None,
        procedural_maintenance_threshold: int | None = None,
        cancel: Any = None,
        resume_turn: bool | None = None,
    ) -> RunResult:
        """组装 registry → 委托 runner.run（不实现执行循环）。

        `settings` 承载模型与 `max_steps`；`memory` 是共享基础设施；
        `user_id` 是唯一身份入口（会话归属 + 记忆 scope 派生）；
        `corpora` 限定知识库范围（`AgentBindings.knowledge` 装配后传入）。

        **续跑要点**：`session_id=` 只在**复用同一个 `store`** 时才有历史。
        不传 `store` 时每次 run 都会新建一个 `in_memory` 存储，上次的会话读不到。
        """
        # 显式参数 > agent.runtime > SDK 默认（None 交给 runner）
        resolved_max_steps = max_steps if max_steps is not None else self.runtime.max_steps
        resolved_max_handoffs = (
            max_handoffs if max_handoffs is not None else self.runtime.max_handoffs
        )
        return await runner_run(
            settings,
            self.registry(extra_tools),
            self.instructions,
            task,
            max_steps=resolved_max_steps,
            max_handoffs=(resolved_max_handoffs if resolved_max_handoffs is not None else 3),
            agent=self.name,
            bus=bus,
            provider=provider,
            session_id=session_id,
            store=store,
            context_manager=context_manager,
            cognition=self._compose(cognition),
            # `mailbox` 是 `user_messages` + `follow_ups` 的合并写法（更常用）
            user_messages=mailbox.steering_stream if mailbox else user_messages,
            follow_ups=mailbox.follow_up_stream if mailbox else follow_ups,
            procedural_context=procedural_context,
            user_id=user_id,
            parent_session_id=parent_session_id,
            corpora=corpora,
            memory_maintenance_threshold=memory_maintenance_threshold,
            memory_maintenance_batch=memory_maintenance_batch,
            procedural_maintenance_threshold=procedural_maintenance_threshold,
            cancel=cancel,
            resume_turn=resume_turn,
        )

    async def regenerate(
        self,
        entry_id: str,
        *,
        settings: Settings,
        session_id: str,
        user_id: str = "local",
        store: SessionStore | None = None,
        **kwargs: Any,
    ) -> RunResult:
        """丢弃 `entry_id` 那条助手回复，**从它的 parent 重新生成**。

        语义（对齐 desktop 的 `retry_message`）：

        - 只重新生成，**不重复追加用户提问**（那条 user 消息已经在树上）
        - 旧回复**不删除**：树结构里它只是离开了 leaf 路径（可以 fork 回去）
        - 用户消息还没得到回复时也能用（`entry_id` 指向那条 user 消息）

        实现是**三个动作**：
        1. `active_leaf_id` 指回目标的 parent
        2. 重新加载会话（leaf 变了 → `pending_turn_start()` 变成那条 user 消息）
        3. `run(resume_turn=True)` —— loop 看到 leaf 上有个没收尾的 turn，直接接着生成

        `kwargs` 透传给 `run()`（`cognition` / `bus` / `provider` / `max_steps` …）。
        """
        from sec.storage.session_store import SessionStore as _Store

        effective_store = store or _Store.from_settings(settings)
        snapshot = await effective_store.load(session_id, user_id=user_id)
        if snapshot is None:
            raise ValueError(f"session not found: {session_id!r}")
        target = next((entry for entry in snapshot.entries if entry.id == entry_id), None)
        if target is None:
            raise ValueError(f"entry not found in session {session_id!r}: {entry_id!r}")
        if target.parent_id is None:
            raise ValueError(
                f"cannot regenerate the root entry {entry_id!r} (nothing before it to retry)"
            )
        await effective_store.update_active_leaf(session_id, snapshot.version, target.parent_id)
        return await self.run(
            "",
            settings=settings,
            session_id=session_id,
            user_id=user_id,
            store=effective_store,
            resume_turn=True,
            **kwargs,
        )

    def run_sync(
        self,
        task: str,
        *,
        settings: Settings,
        cognition: Cognition | None = None,
        bus: EventBus | None = None,
        user_id: str = "local",
        corpora: tuple[str, ...] | None = None,
        session_id: str | None = None,
        store: SessionStore | None = None,
        context_manager: ContextManager | None = None,
        provider: ModelProvider | None = None,
        extra_tools: tuple[Tool, ...] = (),
        user_messages: AsyncIterator[str] | None = None,
        follow_ups: AsyncIterator[str] | None = None,
        mailbox: Mailbox | None = None,
        procedural_context: ProceduralContext | None = None,
        memory_maintenance_threshold: int | None = None,
        memory_maintenance_batch: int | None = None,
        procedural_maintenance_threshold: int | None = None,
        cancel: Any = None,
        resume_turn: bool | None = None,
    ) -> RunResult:
        """`run()` 的同步版（内部 `asyncio.run`），供脚本 / 同步框架调用。

        等价于：

            asyncio.run(agent.run(task, settings=settings, ...))

        **只能在没有事件循环的地方调用**。已经处在异步上下文（Jupyter、FastAPI
        的 async 端点、`async def` 函数体）时请用 `await agent.run(...)`——
        这里会抛出明确错误，而不是让 `asyncio.run` 抛它自己的隐晦报错。

        续跑同样要**复用同一个 `store`**：

            store = SessionStore("in_memory")
            r1 = agent.run_sync("第一问", settings=s, store=store)
            r2 = agent.run_sync("第二问", settings=s, store=store, session_id=r1.session_id)

        注意：`bus` / `store` / `memory` 是跨事件循环复用的对象。若它们在别的
        事件循环里创建过（例如 `Database` 连接池），`asyncio.run` 新建的循环可能
        不兼容——同步场景建议每次新建，或复用 `in_memory` 后端。
        """
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # 没有运行中的循环：可以安全新建一个
            return asyncio.run(
                self._run_and_cleanup(
                    task,
                    settings=settings,
                    cognition=self._compose(cognition),
                    bus=bus,
                    user_id=user_id,
                    corpora=corpora,
                    session_id=session_id,
                    store=store,
                    context_manager=context_manager,
                    provider=provider,
                    extra_tools=extra_tools,
                    procedural_context=procedural_context,
                    memory_maintenance_threshold=memory_maintenance_threshold,
                    memory_maintenance_batch=memory_maintenance_batch,
                    procedural_maintenance_threshold=procedural_maintenance_threshold,
                    cancel=cancel,
                )
            )
        raise RuntimeError(
            "run_sync() cannot be called from a running event loop; "
            "use `await agent.run(...)` instead"
        )

    async def _run_and_cleanup(
        self,
        task: str,
        *,
        provider: ModelProvider | None = None,
        store: SessionStore | None = None,
        **kwargs: Any,
    ) -> RunResult:
        """`run_sync` 的内部包装：**loop 关闭前**清掉绑定在该 loop 上的资源。

        两类资源：
        - provider 的 HTTP 客户端（AsyncOpenAI 的连接池）
        - `store` 的数据库引擎（asyncpg / aiosqlite 的连接）

        `run_sync` 每次 `asyncio.run()` 新建事件循环；不清理的话，第二次调用
        会拿到绑定到已关闭循环的连接，报 `Event loop is closed` /
        `got Future attached to a different loop`。
        """
        try:
            return await self.run(task, provider=provider, store=store, **kwargs)
        finally:
            if provider is not None:
                await provider.aclose()
            # 数据库连接必须在本 loop 关闭前释放（下一个 run_sync 会重建连接池）
            database = getattr(store, "database", None) if store is not None else None
            if database is not None:
                await database.close()
