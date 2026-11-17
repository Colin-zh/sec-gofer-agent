"""后台 agent 任务：把分钟级的 `agent.run()` 从 HTTP 请求里剥离。

设计见 `docs/notes/SecGoferServer/runs.md`。

三条不变量：

1. **一个 session 同时只有一个 run** —— 撞乐观锁的代价已经花掉 token，要在入口拦。
2. **事件只走 `RunHandle.bus`** —— WS 订阅它，cancel 也通过它。
3. **收尾一定清理** —— `finally` 里摘除 task 与 lock，否则 `active()` 永远返回旧 handle。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sec import Agent, EventBus, RunResult, SessionStore
from sec.config.settings import Settings
from sec.runtime.mailbox import Mailbox
from sec.utils.id import new_id
from sec.utils.logging import get_logger

logger = get_logger(__name__)


class RunConflictError(RuntimeError):
    """同一个 session 已有正在跑的 run。"""


@dataclass(frozen=True, slots=True)
class RunHandle:
    """一次后台 run 的句柄。"""

    run_id: str
    session_id: str
    bus: EventBus
    user_id: str = "local"
    agent_id: str = ""
    """这次 run 用的 agent（会话配置优先，`send_message` 的 body 次之）。"""
    mailbox: Mailbox = field(default_factory=Mailbox)
    """用户消息投递箱：`steer()` 插当前 turn，`follow_up()` 排队等下一个。"""


@dataclass(slots=True)
class _Slot:
    """session 级的互斥 + task 登记。"""

    handle: RunHandle
    task: asyncio.Task[None]
    # 收尾信号：`wait()` 等地就是这个
    done: asyncio.Event = field(default_factory=asyncio.Event)
    result: RunResult | None = None
    error: str | None = None
    cancelled: bool = False


class RunManager:
    """管理进行中的 agent run。

    `agent_factory` 让 P0 用硬编码 agent、P2 换成 `harness.load_all()` 的产物，
    而不改这里。
    """

    def __init__(
        self,
        *,
        store: SessionStore,
        settings: Settings,
        agent_factory: Callable[[str, str], Agent],
        timeout_s: float = 900.0,
        provider: Any = None,
        bus_setup: Callable[[EventBus, str], None] | None = None,
        trace_store: Any = None,
        cognition: Any = None,
        agents: Any = None,
        memory_every: int = 0,
        procedural_every: int = 0,
        memory_batch: int = 0,
        procedural: Any = None,
    ) -> None:
        self._store = store
        self._settings = settings
        self._agent_factory = agent_factory
        self._timeout_s = timeout_s
        #: 测试注入假 provider；生产为 None（`Agent.run` 按 settings 自建）
        self._provider = provider
        #: 每次新建 bus 后挂东西（guardrails / attach / 自定义订阅）。
        #: 签名 `(bus, user_id)`：策略要按**当次身份**查规则，否则 A 用户的
        #: 「已记住」会被 B 用户命中（或者反过来，永远查不到）。
        #: 用回调而不是在 RunManager 里 import guardrails —— 保持它只依赖 SDK 核心。
        self._bus_setup = bus_setup
        #: trace 落库。**在 `_drive` 的 finally 里 flush** —— 不能挂在 WS 上：
        #: 前端收到 `run_end` 就关连接，`_sender` 被 cancel，flush 永远不跑
        #: （实测：trace 表一直是空的）。
        self._trace_store = trace_store
        #: 记忆 / 知识库（`Cognition`）。`None` = 没配 embedding，纯对话。
        self._cognition = cognition
        #: `AgentRegistry`：查 agent 配了哪些语料库（会话只能追加）。
        self._agents = agents
        #: 攒够多少个未整理的 turn 才沉淀记忆（0 = 关闭）。**这是记忆唯一的写入入口**。
        self._memory_every = memory_every or None
        self._procedural_every = procedural_every or None
        #: 单次整理最多补几个 turn（积压时不要一次跑完）
        self._memory_batch = memory_batch or None
        #: 程序记忆（每用户一套 `ProceduralStore`）。`None` = 没配模型，整体关闭。
        self._procedural = procedural
        self._slots: dict[str, _Slot] = {}  # session_id -> slot
        #: 挂起（`waiting_input`）时仍排队未消费的 steer/followup；
        #: 审批续跑时灌回新 mailbox（否则 run 级 mailbox 一死就丢了）。
        self._suspended_mail: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {}
        self._by_run: dict[str, str] = {}  # run_id -> session_id
        # **每个 session 一个常驻 EventBus**（不是每个 run 一个）。
        # 订阅者（WS 连接）比单个 run 活得久：用户可能在 WS 空闲时才发消息，
        # 也可能用 REST 发消息——两种情况下 WS 都必须已经在监听。
        self._buses: dict[str, EventBus] = {}
        self._lock = asyncio.Lock()

    def bus_for(self, session_id: str, user_id: str = "local") -> EventBus:
        """取该 session 的常驻 bus（首次创建时挂 `bus_setup`，如 guardrails）。

        **必须在 run 启动前调用**（WS 连接时就要订阅），否则收不到前几个事件。
        """
        bus = self._buses.get(session_id)
        if bus is None:
            bus = EventBus()
            if self._bus_setup is not None:
                self._bus_setup(bus, user_id)
            # trace 订阅也挂在这里（幂等）：**不能只在 WS 连接时挂** ——
            # curl / REST 触发 run 时没有 WS，trace 就永远收不到事件（实测）。
            if self._trace_store is not None:
                self._trace_store.attach(bus, session_id=session_id, user_id=user_id)
            self._buses[session_id] = bus
        return bus

    def drop_bus(self, session_id: str) -> None:
        """会话删除时清掉 bus（避免字典无限增长）。"""
        self._buses.pop(session_id, None)

    @property
    def agent_factory(self) -> Callable[[str, str], Agent]:
        """审批续跑要同一个 registry（工具面必须与首次 run 一致）。"""
        return self._agent_factory

    # ── 查询 ──

    def active(self, session_id: str) -> RunHandle | None:
        """该 session 正在跑的 handle（没有则 None）。"""
        slot = self._slots.get(session_id)
        return slot.handle if slot is not None else None

    def handle_of(self, run_id: str) -> RunHandle | None:
        session_id = self._by_run.get(run_id)
        return self.active(session_id) if session_id else None

    # ── 启动 ──

    async def start(
        self,
        *,
        session_id: str,
        task: str,
        agent_id: str | None = None,
        user_id: str = "local",
        resume: bool = False,
        fresh: bool = False,
        regenerate: str | None = None,
        subscribe: Callable[[EventBus, str], None] | None = None,
    ) -> RunHandle:
        """启动一次 run。

        `resume=True` 用于审批后继续：SDK 的 `approve()` 只写 tool_result，
        必须**再调一次 `run()`** 才会往下跑（判据在 `runtime/runner.py`：
        状态 RUNNING + pending_turn_start + 末尾是 tool_result）。

        `fresh=True` 用于 `mode=replace`：用户发了**新消息**，旧任务作废。
        它会强制 `resume_turn=False` —— 否则（session 状态是 CANCELLED/FAILED 时）
        `runner` 的自动判据会把它当成「断点续跑」，结果**新消息没进树**、
        旧任务被接着跑完（实测）。

        `regenerate=<entry_id>` 用于「重试」：走 `Agent.regenerate()`，
        把 leaf 指回那条回复的 parent 再生成，**不重复追加用户提问**。
        它和 `task` 互斥（走这条路径时 `task` 被忽略）。
        """
        async with self._lock:
            if session_id in self._slots:
                raise RunConflictError(f"session {session_id!r} is already running")

            # 复用 session 的常驻 bus：WS 在连接时就订阅了它，
            # 所以「REST 发消息 + WS 收流式」才能成立。
            bus = self.bus_for(session_id, user_id)
            # 会话级 agent 配置优先（用户选过的），body 的 agent_id 只是首轮兜底
            snapshot = await self._store.load(session_id, user_id=user_id)
            if snapshot is not None and snapshot.agent_id:
                agent_id = snapshot.agent_id
            elif agent_id and snapshot is not None:
                # **首轮就把 agent_id 持久化**：否则审批续跑（`_resume` 不带 agent_id）
                # 会回退到默认 `assistant` —— 那个 agent 手里没有当前工具，
                # `approve()` 拿到的是 `tool not found`（实测）。
                try:
                    await self._store.update_settings(
                        session_id, agent_id=agent_id, user_id=user_id
                    )
                except Exception:  # noqa: BLE001 — 写配置失败不该拦住发送
                    logger.warning("持久化 session.agent_id 失败（session=%s）", session_id)
            handle = RunHandle(
                run_id=new_id(),
                session_id=session_id,
                bus=bus,
                user_id=user_id,
                agent_id=agent_id or "",
                mailbox=Mailbox(),
            )
            # 把挂起时存下的排队消息灌回新 mailbox（见 `_suspended_mail`）
            pending_steer, pending_follow = self._suspended_mail.pop(session_id, ((), ()))
            for text in pending_steer:
                handle.mailbox.steer(text)
            for text in pending_follow:
                handle.mailbox.follow_up(text)
            # ⚠️ 订阅必须在 `create_task` **之前**：run 可能几十毫秒就跑完，
            # 先启动再订阅会漏掉全部事件（实测只收到 run_start + run_end）。
            if subscribe is not None:
                subscribe(bus, handle.run_id)
            agent = self._agent_factory(handle.agent_id, handle.user_id)
            slot = _Slot(
                handle=handle,
                task=asyncio.create_task(
                    self._drive(
                        handle,
                        agent,
                        task=task,
                        resume=resume,
                        fresh=fresh,
                        regenerate=regenerate,
                    )
                ),
            )
            self._slots[session_id] = slot
            self._by_run[handle.run_id] = session_id
            return handle

    async def _drive(
        self,
        handle: RunHandle,
        agent: Agent,
        *,
        task: str,
        resume: bool,
        fresh: bool = False,
        regenerate: str | None = None,
    ) -> None:
        """跑一次；异常 / 超时 / 取消都收敛成 slot 上的状态。"""
        slot = self._slots[handle.session_id]
        # 会话级配置：记忆开关 / 追加语料库 / 用哪个 agent
        snapshot = await self._store.load(handle.session_id, user_id=handle.user_id)
        memory_on = snapshot.memory_enabled if snapshot is not None else True
        extra_corpora = snapshot.knowledge_corpora if snapshot is not None else ()
        agent_corpora = (
            self._agents.corpora_for(handle.user_id, handle.agent_id)
            if self._agents is not None
            else ()
        )
        # **只增不减**：agent 配的是能力边界，会话只能追加
        corpora = tuple(dict.fromkeys((*agent_corpora, *extra_corpora)))
        # 三个条件都要满足才沉淀：有 cognition（配了 embedding）、记忆开关开着、
        # threshold > 0。**`cognition=None` 时传 threshold 会让 runner 直接抛
        # 「automatic maintenance requires cognition= with a Memory」**（实测：
        # 没配 embedding 的环境每个 run 都 500）。
        # 记忆开关是**两档的会话级开关**（web 上就一个「记忆 开/关」）：
        #   开 → 每轮结束都沉淀（阈值 = 1，两个变量一起）
        #   关 → 完全不沉淀（阈值 = None）
        # **全局 `SEC_MEMORY_MAINTENANCE_EVERY` 不参与会话**：它只给
        # SDK / 脚本直调 `run()` 用（那里没有「会话开关」这个概念）。
        can_maintain = self._cognition is not None and memory_on
        memory_threshold = 1 if can_maintain else None
        # **程序记忆（procedural）这里不能跟着开**：`runner` 要求
        # `ProceduralMaintainer` + `Procedural` + `ProceduralContext` 三者齐全，
        # server 只装配了 `Cognition`（含 memory/knowledge）。设 1 会让
        # `run()` 直接抛 `ValueError: automatic procedural maintenance requires ...`
        # —— 每个 run 都 500（实测）。
        # 要开得先把那三件套接上，见 `docs/notes/SecGoferAgent/memory/procedural*.md`。
        # 程序记忆 store：**只在 cognition 存在时**才有意义（procedural 要挂进
        # `Cognition`）。`cognition=None`（没配 embedding/model）时传
        # `procedural_context` 会让 runner 报
        # `procedural_context requires cognition.procedural`。
        procedural_store = (
            self._procedural.for_user(handle.user_id)
            if (self._procedural is not None and self._cognition is not None)
            else None
        )
        procedural_threshold = 1 if (can_maintain and procedural_store is not None) else None

        common: dict[str, Any] = {
            "settings": self._settings,
            "store": self._store,
            "bus": handle.bus,
            "user_id": handle.user_id,
            "session_id": handle.session_id,
            "provider": self._provider,
            "mailbox": handle.mailbox,
            # 记忆 / 知识：`_cognition_for` 按开关裁剪，`corpora` 限定知识范围
            "cognition": self._cognition_for(memory_on, handle.user_id),
            "corpora": corpora or None,
            # **记忆沉淀**：不传这两个就永远不会写记忆（检索侧接好了也没数据）
            "memory_maintenance_threshold": memory_threshold,
            "memory_maintenance_batch": self._memory_batch,
            "procedural_maintenance_threshold": procedural_threshold,
            "procedural_context": (
                self._procedural.context_for(handle.user_id)
                if self._procedural is not None
                else None
            )
            if procedural_store is not None
            else None,
            # 强制新 turn：不走「断点续跑」的自动判据
            "resume_turn": False if fresh else None,
        }
        try:
            async with asyncio.timeout(self._timeout_s):
                slot.result = (
                    await agent.regenerate(regenerate, **common)
                    if regenerate is not None
                    else await agent.run(task, **common)
                )
            # **跨挂起保留排队的 steer/followup**：run 在 `waiting_input` 时
            # 不再吞 follow-up（否则会插进 tool_call / tool_result 之间 → 400），
            # 但 mailbox 是 run 级的，不搬走就丢了。审批续跑时重新灌回去。
            if slot.result is not None and slot.result.approval_pending:
                self._suspended_mail[handle.session_id] = (
                    tuple(handle.mailbox.pending_steering_texts()),
                    tuple(handle.mailbox.pending_follow_up_texts()),
                )
            else:
                self._suspended_mail.pop(handle.session_id, None)
        except asyncio.CancelledError:
            slot.cancelled = True
            logger.info("run cancelled", extra={"run_id": handle.run_id})
            raise
        except TimeoutError:
            slot.cancelled = True
            slot.error = f"run exceeded {self._timeout_s:.0f}s"
            logger.warning("run timed out", extra={"run_id": handle.run_id})
        except Exception as exc:  # noqa: BLE001 — 失败要变成 run_end 帧，不是 500
            slot.error = f"{type(exc).__name__}: {exc}"
            logger.exception("run failed", extra={"run_id": handle.run_id})
        finally:
            # trace 落库是 **run 的生命周期**，不是 WS 连接的生命周期
            if self._trace_store is not None:
                try:
                    await self._trace_store.flush()
                except Exception:  # noqa: BLE001 — 落库失败不该影响 run 的收尾
                    logger.exception("trace flush failed")
            slot.done.set()
            # 摘除登记：必须在 done.set() 之后，让 wait() 先拿到结果
            async with self._lock:
                if self._slots.get(handle.session_id) is slot:
                    del self._slots[handle.session_id]
                self._by_run.pop(handle.run_id, None)

    def _cognition_for(self, memory_enabled: bool, user_id: str = "local") -> Any:
        """按会话开关裁剪 `Cognition`。

        「关记忆」只关**长期记忆**（事实 / 情节）：知识库和程序记忆（技能）
        不受影响 —— SDK 的 `Cognition` 本来就支持 `memory=None` 的四象限组合，
        不需要新造「记忆策略」概念。
        """
        if self._cognition is None:
            return None
        # **procedural 是 per-user 的**（`RepoStore` 的 scope 构造时定死），
        # 所以每次 run 都要按当前用户取一份，不能复用全局那个。
        procedural = self._procedural.for_user(user_id) if self._procedural is not None else None
        if memory_enabled and procedural is None:
            return self._cognition
        from sec.cognition.api import Cognition

        return Cognition(
            memory=self._cognition.memory if memory_enabled else None,
            knowledge=self._cognition.knowledge,
            procedural=procedural,
            # 私有字段（`Cognition` 没暴露 `source_weights` 的 property）
            source_weights=self._cognition._source_weights,  # noqa: SLF001
        )

    # ── 控制 ──

    async def approve_routed(
        self,
        store: Any,
        session_id: str,
        tool_use_id: str,
        arguments: dict[str, Any] | None,
        *,
        user_id: str,
        require_waiting: bool = True,
    ) -> None:
        """审批：普通 pending 直接批；子 run（as_tool）pending 路由到子 session。

        `require_waiting=False` 用于**批量审批**（批完一条后状态已是 RUNNING）。
        """
        from sec.runtime.runner import approve, clear_pending_approval

        snapshot = await store.load(session_id, user_id=user_id)
        if snapshot is None:
            raise ValueError(f"session not found: {session_id}")
        target = next((p for p in snapshot.pending_approval if p.tool_use_id == tool_use_id), None)
        if target is None:
            raise ValueError(f"pending approval not found: {tool_use_id}")
        if target.sub_session_id and target.sub_tool_use_id:
            # 子 run 审批：用子 agent 的 registry，路由到子 session
            sub_agent = self._agent_factory(target.sub_agent or "", user_id)
            await approve(
                store,
                sub_agent.registry(),
                target.sub_session_id,
                target.sub_tool_use_id,
                arguments,
                user_id=user_id,
                require_waiting=require_waiting,
            )
            # 清父 session 的这条 + 父转 RUNNING（之后父 resume 续跑）
            await clear_pending_approval(store, session_id, tool_use_id, user_id=user_id)
        else:
            # **优先用 pending 自带的执行 agent**；旧 pending 没有这个字段时，
            # 回退到 session.agent_id，并且校验它手里**确实有**这把工具 ——
            # 否则 `approve()` 会写一条 `tool not found` 的错误结果。
            preferred = target.agent or snapshot.agent_id or ""
            agent = self._agent_factory(preferred, user_id)
            if agent.registry().get(target.name) is None and self._agents is not None:
                agent = self._agents.agent_with_tool(user_id, target.name, prefer=preferred)
            await approve(
                store,
                agent.registry(),
                session_id,
                tool_use_id,
                arguments,
                user_id=user_id,
                require_waiting=require_waiting,
            )

    async def deny_routed(
        self,
        store: Any,
        session_id: str,
        tool_use_id: str,
        *,
        user_id: str,
        require_waiting: bool = True,
    ) -> None:
        """拒绝：普通 pending 直接拒；子 run pending 路由到子 session。"""
        from sec.runtime.runner import clear_pending_approval, deny

        snapshot = await store.load(session_id, user_id=user_id)
        if snapshot is None:
            raise ValueError(f"session not found: {session_id}")
        target = next((p for p in snapshot.pending_approval if p.tool_use_id == tool_use_id), None)
        if target is None:
            raise ValueError(f"pending approval not found: {tool_use_id}")
        if target.sub_session_id and target.sub_tool_use_id:
            await deny(
                store,
                target.sub_session_id,
                target.sub_tool_use_id,
                user_id=user_id,
                require_waiting=require_waiting,
            )
            await clear_pending_approval(store, session_id, tool_use_id, user_id=user_id)
        else:
            await deny(
                store, session_id, tool_use_id, user_id=user_id, require_waiting=require_waiting
            )

    def deliver(self, session_id: str, text: str, mode: str) -> bool:
        """往正在跑的 run 投一条用户消息（`steer` / `followup`）。

        返回 `False` 表示当前没有 run —— 调用方应该改成正常发消息（起新 run）。
        """
        slot = self._slots.get(session_id)
        if slot is None:
            return False
        if mode == "steer":
            slot.handle.mailbox.steer(text)
        elif mode == "followup":
            slot.handle.mailbox.follow_up(text)
        else:
            raise ValueError(f"unknown deliver mode: {mode!r}")
        return True

    async def cancel(self, run_id: str) -> bool:
        """取消；已结束返回 False（幂等）。"""
        session_id = self._by_run.get(run_id)
        if session_id is None:
            return False
        slot = self._slots.get(session_id)
        if slot is None or slot.task.done():
            return False
        slot.task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await slot.task
        return True

    async def wait(self, run_id: str) -> RunResult | None:
        """等一次 run 结束（WS 端点用它决定何时发 `run_end`）。"""
        session_id = self._by_run.get(run_id)
        slot = self._slots.get(session_id) if session_id else None
        if slot is None:
            return None
        await slot.done.wait()
        return slot.result

    async def wait_idle(self, session_id: str) -> None:
        """等这个 session 上**没有**正在跑的 run（上限 30 秒）。

        审批续跑前必须调：`AGENT_END` 帧发出时 `_drive` 的 `finally` 还没执行，
        slot 仍在字典里 —— 直接 `start()` 会撞 `RunConflictError`（实测偶发）。
        """
        try:
            async with asyncio.timeout(30.0):
                while (slot := self._slots.get(session_id)) is not None:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(slot.done.wait(), timeout=0.05)
        except TimeoutError as exc:
            raise RunConflictError(f"session {session_id!r} still running") from exc

    def outcome(self, run_id: str) -> dict[str, Any]:
        """给 WS 用的收尾信息（result / error / cancelled）。"""
        session_id = self._by_run.get(run_id)
        slot = self._slots.get(session_id) if session_id else None
        if slot is None:
            return {"finished": True, "error": None, "cancelled": False}
        return {
            "finished": slot.done.is_set(),
            "error": slot.error,
            "cancelled": slot.cancelled,
            "result": slot.result,
        }
