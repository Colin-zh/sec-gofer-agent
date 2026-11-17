"""会话域：CRUD + 发消息 + 取消 + 审批。

契约见 `docs/notes/SecGoferServer/api.md`。所有端点都是 **SDK 的薄封装**。
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field

from sec import SessionStatus
from sec.exceptions import StorageError
from sec.messages.message import UserMessage
from sec.session.session import Session
from sec.session.transcript import display_name, preview_of, transcript
from sec.utils.id import new_id
from sec_server.deps import AgentsDep, RulesDep, RunsDep, StoreDep, UserDep
from sec_server.runs import RunConflictError

router = APIRouter(tags=["sessions"])


# ── 请求 / 响应模型 ────────────────────────────────────


class CreateSessionBody(BaseModel):
    name: str = ""
    session_id: str | None = None
    # **建会话时就带上配置**（否则前端得建完立刻 PATCH 一次，多一个来回，
    # 而且中间的「新建对话」会因为 agent 是 default 而闪一下）。
    agent_id: str | None = Field(default=None, max_length=64)
    memory_enabled: bool | None = None
    knowledge_corpora: list[str] | None = None


class SessionSettingsBody(BaseModel):
    """会话级配置。全部可选，只改传了的（`model_fields_set` 语义）。

    - `name`：空字符串 = 清除（回落预览 / 「新对话」）
    - `agent_id`：空 = 服务端 default
    - `memory_enabled`：长期记忆开关（不影响知识库 / 技能）
    - `knowledge_corpora`：**追加**的语料库。agent 在 `KnowledgeBinding` 里配的
      是能力边界，这里只能加不能减（运行时取并集）。
    """

    name: str | None = Field(default=None, max_length=200)
    agent_id: str | None = Field(default=None, max_length=64)
    memory_enabled: bool | None = None
    knowledge_corpora: list[str] | None = None


class SendMessageBody(BaseModel):
    text: str = Field(min_length=1)
    agent_id: str | None = None
    mode: Literal["replace", "steer", "followup"] = "replace"
    """对齐 desktop 的三种发送方式：

    - `replace`：取消当前 run（若有）后重发
    - `steer`：插进**当前** turn，模型下一次迭代就能看到
    - `followup`：排队，**当前 turn 结束后**开新 turn
    """


class ApproveBody(BaseModel):
    arguments: dict[str, Any] | None = None
    """非空 = 采纳修改后的参数（对齐 SDK 的 `approve(arguments=)`）。"""

    remember: Literal["tool", "exact"] | None = None
    """非空 = 「批准并记住」：写一条 `approval_rules`，以后同类调用不再问。

    - `tool`：整个工具放行（用户要承担风险，UI 上必须写清）
    - `exact`：只放行完全相同的参数（保守，但很少命中）
    """


class ProcessStepOut(BaseModel):
    """一步「过程」：思考片段或一次工具调用（含结果）。"""

    kind: Literal["reasoning", "tool"]
    label: str
    detail: str
    """工具参数摘要，结果到了之后追加 `→ 结果`。"""
    tool_use_id: str | None
    is_error: bool
    running: bool = False
    """工具**还在执行**（`tool_start` 已到、`tool_end` 未到）。只用于实时展示。"""
    delegate_to: str | None = None
    """委派目标 agent 名（该工具是 `ref: agent:` 的 as_tool 委派时）。
    前端据此渲染「委派 X」，否则 as_tool 委派在对话里只是一个普通工具调用。"""


class HandoffOut(BaseModel):
    """交接说明：`{from, to}`。"""

    from_: str = Field(alias="from", serialization_alias="from")
    to: str


class MessageOut(BaseModel):
    id: str
    parent_id: str | None
    role: str
    text: str
    timestamp: float
    """`role` 只会是 `user` / `assistant`。

    **`tool_result` 消息不作为独立条目返回** —— 它们被合并进上一条 assistant 的
    `process`。否则前端会把工具输出当成一次单独的助手回复渲染（实测很难看）。
    """
    process: list[ProcessStepOut]
    stop_reason: str = ""
    """`stop` / `max_steps` / `refrained` … —— 前端据此提示「回答被截断」。"""
    duration_ms: int | None = None
    """这个 turn 的墙钟耗时（毫秒）。流式期由 `run_end.duration_ms` 填，
    刷新后由服务端按时间戳差算出来。"""
    handoff: HandoffOut | None = None
    """交接说明（`metadata.sec.handoff`）：`{from, to}`。只有交接产生的
    user 消息有 —— 前端据此渲染「交接」标记。"""


class PendingOut(BaseModel):
    tool_use_id: str
    name: str
    arguments: dict[str, Any]
    suggestion: dict[str, Any] | None = None


class SessionSummaryOut(BaseModel):
    id: str
    name: str
    display_name: str
    status: str
    created_at: float
    updated_at: float
    message_count: int
    tokens_input: int
    tokens_output: int
    cost: float
    preview: str = ""


class SessionsOut(BaseModel):
    """会话列表。**不返回裸 dict**：那样 OpenAPI 里不会出现 `SessionSummaryOut`，
    前端就只能手抄一份类型（重复建设）。"""

    items: list[SessionSummaryOut]


class SessionDetailOut(BaseModel):
    id: str
    name: str
    display_name: str
    # ── 会话级配置（前端输入栏展示用）──
    agent_id: str = ""
    agent_name: str = ""
    memory_enabled: bool = True
    knowledge_corpora: list[str] = Field(default_factory=list)
    """`name` → 首条用户消息 → 「新对话」。回落规则在 SDK，web 不要再算一遍。"""
    status: str
    version: int
    active_leaf_id: str | None
    user_id: str
    messages: list[MessageOut]
    pending_approval: list[PendingOut]
    tokens_input: int = 0
    tokens_output: int = 0
    cost_usd: float = 0.0
    running_run_id: str | None = None
    # ── 排队中的 steer / followup（刷新后也要能重建排队栏）──
    pending_steering: list[str] = Field(default_factory=list)
    pending_follow_ups: list[str] = Field(default_factory=list)


class RunStartedOut(BaseModel):
    run_id: str
    session_id: str
    ws: str


# ── 会话 CRUD ─────────────────────────────────────────


@router.get("/sessions")
async def list_sessions(
    store: StoreDep,
    user_id: UserDep,
    limit: int = 50,
    offset: int = 0,
    state: str | None = None,
) -> SessionsOut:
    items = await store.list_sessions(
        user_id=user_id, status=state, limit=max(1, min(limit, 200)), offset=max(0, offset)
    )
    return SessionsOut(
        items=[
            SessionSummaryOut(
                id=item.id,
                name=item.name,
                display_name=item.display_name,
                status=item.status,
                created_at=item.created_at,
                updated_at=item.updated_at,
                message_count=item.message_count,
                tokens_input=item.tokens_input,
                tokens_output=item.tokens_output,
                cost=item.cost,
                preview=item.preview,
            )
            for item in items
        ]
    )


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
async def create_session(
    body: CreateSessionBody, store: StoreDep, user_id: UserDep
) -> dict[str, str]:
    session_id = body.session_id or new_id()
    try:
        await store.create_session(session_id, "idle", user_id=user_id, name=body.name)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    # **建完立刻落配置**：`create_session` 只收 `name`（store 层签名限制），
    # 其余走现成的 `update_settings`。之前漏了这步，`agent_id` 传进来会被静默丢弃
    # （实测：选 `zz-supervisor` 建的会话，`sessions.agent_id` 是空串 → 跑的是通用 agent）。
    if body.agent_id is not None or body.memory_enabled is not None or body.knowledge_corpora:
        await store.update_settings(
            session_id,
            agent_id=body.agent_id,
            memory_enabled=body.memory_enabled,
            knowledge_corpora=tuple(body.knowledge_corpora or ()),
            user_id=user_id,
        )
    return {"id": session_id}


def _delegation_map(agents: Any, user_id: str) -> dict[str, str]:
    """工具别名 → 委派目标 agent 名（`ref: agent:` 的 tools）。"""
    mapping: dict[str, str] = {}
    if agents is None:
        return mapping
    for loaded in agents.registry_for(user_id).values():
        for binding in loaded.definition.bindings.tools:
            if getattr(binding.ref, "namespace", "") == "agent":
                mapping[binding.alias] = binding.ref.resource_id
    return mapping


def _serialize_messages(
    snapshot: Any, agents: Any = None, user_id: str = "local"
) -> list[MessageOut]:
    """`SessionSnapshot` → 前端可渲染列表。

    **投影逻辑在 SDK**（`sec.session.transcript`）：只取 leaf 路径、`tool_result`
    合并进 assistant 的 `process`、按 turn 算耗时、工具参数压成一行。
    这里只做字段名映射（Pydantic 模型负责给出 OpenAPI schema）。
    """
    delegation = _delegation_map(agents, user_id)
    return [
        MessageOut(
            id=message.id,
            parent_id=message.parent_id,
            role=message.role,
            text=message.text,
            timestamp=message.timestamp,
            process=[
                ProcessStepOut(
                    kind=step.kind,
                    label=step.label,
                    detail=step.detail,
                    tool_use_id=step.tool_use_id,
                    is_error=step.is_error,
                    delegate_to=(delegation.get(step.label) if step.kind == "tool" else None),
                )
                for step in message.process
            ],
            stop_reason=getattr(message, "stop_reason", "") or "",
            duration_ms=message.duration_ms,
            handoff=(HandoffOut.model_validate(message.handoff) if message.handoff else None),
        )
        for message in transcript(Session.from_snapshot(snapshot))
    ]


def _display_name_of(snapshot: Any) -> str:
    """`name` → 首条用户消息 → 「新对话」（规则在 SDK，前端不再算一遍）。"""
    return display_name(snapshot.name, preview_of(Session.from_snapshot(snapshot)))


@router.get("/sessions/{session_id}")
async def get_session(
    session_id: str, store: StoreDep, runs: RunsDep, agents: AgentsDep, user_id: UserDep
) -> SessionDetailOut:
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"session not found: {session_id}")
    totals = await store.load_totals(session_id, user_id=user_id)
    handle = runs.active(session_id)
    return SessionDetailOut(
        id=snapshot.id,
        name=snapshot.name,
        display_name=_display_name_of(snapshot),
        agent_id=snapshot.agent_id,
        agent_name=(agents.name_of(user_id, snapshot.agent_id) if agents is not None else ""),
        memory_enabled=snapshot.memory_enabled,
        knowledge_corpora=list(snapshot.knowledge_corpora),
        status=snapshot.status,
        version=snapshot.version,
        active_leaf_id=snapshot.active_leaf_id,
        user_id=snapshot.user_id,
        messages=_serialize_messages(snapshot, agents, user_id),
        pending_approval=[
            PendingOut(
                tool_use_id=p.tool_use_id,
                name=p.name,
                arguments=p.arguments,
                suggestion=p.suggestion,
            )
            for p in snapshot.pending_approval
        ],
        tokens_input=totals.input_tokens or 0,
        tokens_output=totals.output_tokens or 0,
        cost_usd=totals.cost_usd or 0.0,
        running_run_id=handle.run_id if handle else None,
        # 排队中的 steer / followup：前端刷新时据此重建排队栏
        pending_steering=(handle.mailbox.pending_steering_texts() if handle else []),
        pending_follow_ups=(handle.mailbox.pending_follow_up_texts() if handle else []),
    )


@router.patch("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def patch_session(
    session_id: str, body: SessionSettingsBody, store: StoreDep, user_id: UserDep
) -> Response:
    """改会话级配置（改名 / 换 agent / 记忆开关 / 追加语料库）。"""
    provided = body.model_fields_set
    if not provided:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "至少传一个字段")
    try:
        if "name" in provided and body.name is not None:
            await store.rename(session_id, body.name, user_id=user_id)
        await store.update_settings(
            session_id,
            agent_id=body.agent_id if "agent_id" in provided else None,
            memory_enabled=body.memory_enabled if "memory_enabled" in provided else None,
            knowledge_corpora=(
                tuple(body.knowledge_corpora or ()) if "knowledge_corpora" in provided else None
            ),
            user_id=user_id,
        )
    except StorageError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: str, version: int, store: StoreDep, user_id: UserDep
) -> Response:
    try:
        await store.delete(session_id, version)
    except StorageError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class ForkBody(BaseModel):
    from_entry_id: str | None = None
    name: str = ""


@router.post("/sessions/{session_id}/fork", status_code=status.HTTP_201_CREATED)
async def fork_session(
    session_id: str, body: ForkBody, store: StoreDep, user_id: UserDep
) -> dict[str, str]:
    """从某条消息分叉出新会话（entry id 全部重分配，见 SDK）。"""
    try:
        fork_id = await store.fork(
            session_id, from_entry_id=body.from_entry_id, user_id=user_id, name=body.name
        )
    except StorageError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return {"id": fork_id}


# ── 发消息 / 取消 ─────────────────────────────────────


@router.post("/sessions/{session_id}/messages", status_code=status.HTTP_202_ACCEPTED)
async def send_message(
    session_id: str,
    body: SendMessageBody,
    store: StoreDep,
    runs: RunsDep,
    user_id: UserDep,
) -> RunStartedOut:
    """立即返回 `run_id`，真正的执行在后台（分钟级，不能等）。

    `mode` 决定这条消息落到哪里（见 `SendMessageBody`）。`steer` / `followup`
    不启动新 run：投进当前 run 的 `Mailbox` 就返回。
    """
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"session not found: {session_id}")

    if body.mode in {"steer", "followup"} and runs.deliver(session_id, body.text, body.mode):
        active = runs.active(session_id)
        return RunStartedOut(
            run_id=active.run_id if active else "",
            session_id=session_id,
            ws=f"/ws?session_id={session_id}",
        )

    if body.mode == "replace":
        # 对齐 desktop：`replace` = 「停止当前后发送」，不是报 409 让用户自己先取消
        active = runs.active(session_id)
        if active is not None:
            await runs.cancel(active.run_id)
            await runs.wait_idle(session_id)

    try:
        handle = await runs.start(
            session_id=session_id,
            task=body.text,
            agent_id=body.agent_id,
            user_id=user_id,
            # 用户**明确发了新消息** → 一定是新 turn。不加这个的话，session 处于
            # CANCELLED / 有 pending turn 时会被当成「断点续跑」，新消息直接丢失。
            fresh=body.mode == "replace",
        )
    except RunConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return RunStartedOut(
        run_id=handle.run_id, session_id=session_id, ws=f"/ws?session_id={session_id}"
    )


@router.post("/sessions/{session_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_run(session_id: str, runs: RunsDep, user_id: UserDep) -> dict[str, bool]:
    handle = runs.active(session_id)
    if handle is None:
        return {"cancelled": False}
    return {"cancelled": await runs.cancel(handle.run_id)}


# ── 审批 ──────────────────────────────────────────────


def _last_user_text(snapshot) -> str:  # noqa: ANN001
    """审批续跑时的检索 query（`resume_turn=True` 时 SDK 不 append，只用它检索）。"""
    for entry in reversed(snapshot.entries):
        if isinstance(entry.message, UserMessage):
            return entry.message.text
    return ""


async def _resume(store, runs, session_id: str, user_id: str) -> RunStartedOut | None:  # noqa: ANN001
    """审批之后必须**再跑一次 run()** —— SDK 的 approve 只写 tool_result。

    判据在 `runtime/runner.py`：状态 RUNNING + pending_turn_start + 末尾 tool_result。
    """
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is not None and getattr(snapshot, "pending_approval", ()):
        # **还有别的等审批**：不要启动新 run —— 它一上来会重派发那些仍未批的工具，
        # 再挂起一次，纯属空转（实测：一个会话因此多出 3 个只有 guardrail span 的 run）。
        # 把状态改回 WAITING_INPUT，等用户处理剩下的（前端有「全部批准」）。
        await store.update_status(session_id, "waiting_input")
        return RunStartedOut(
            run_id="", session_id=session_id, ws=f"/ws?session_id={session_id}"
        )
    # **必须先等旧 run 的 slot 释放**：`waiting_input` 状态在 run 收尾前就已置上，
    # 此时 `_drive` 的 finally 还没跑完，直接 `start()` 会撞 `RunConflictError`
    # （实测：approve 返回 500）。
    await runs.wait_idle(session_id)
    handle = await runs.start(
        session_id=session_id, task=_last_user_text(snapshot) if snapshot else "", user_id=user_id
    )
    return RunStartedOut(
        run_id=handle.run_id, session_id=session_id, ws=f"/ws?session_id={session_id}"
    )


@router.post(
    "/sessions/{session_id}/retry/{entry_id}",
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_message(
    session_id: str,
    entry_id: str,
    store: StoreDep,
    runs: RunsDep,
    user_id: UserDep,
) -> RunStartedOut:
    """重新生成某条助手回复（**不重复追加用户提问**）。

    语义对齐 desktop 的 `retry_message`：树结构里旧回复只是离开 leaf 路径，
    并没有被删除。要找回旧版本用 `fork`（`from_entry_id=` 旧回复）。
    """
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"session not found: {session_id}")
    if entry_id not in {entry.id for entry in snapshot.entries}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"entry not found: {entry_id}")
    handle = await runs.start(session_id=session_id, task="", user_id=user_id, regenerate=entry_id)
    return RunStartedOut(
        run_id=handle.run_id, session_id=session_id, ws=f"/ws?session_id={session_id}"
    )


@router.post(
    "/sessions/{session_id}/approvals/{tool_use_id}/approve",
    status_code=status.HTTP_202_ACCEPTED,
)
async def approve_tool(
    session_id: str,
    tool_use_id: str,
    body: ApproveBody,
    store: StoreDep,
    runs: RunsDep,
    rules: RulesDep,
    user_id: UserDep,
) -> RunStartedOut:
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"session not found: {session_id}")

    # 「批准并记住」：先落规则，再执行（规则立即可用于本 run 的后续同类调用）
    if body.remember is not None:
        target = next((p for p in snapshot.pending_approval if p.tool_use_id == tool_use_id), None)
        if target is not None:
            await rules.remember(
                user_id=user_id,
                tool_name=target.name,
                arguments=body.arguments or target.arguments,
                scope=body.remember,
            )
    try:
        # 子 run（as_tool）pending 会路由到子 session 审批
        await runs.approve_routed(store, session_id, tool_use_id, body.arguments, user_id=user_id)
    except (ValueError, StorageError) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    resumed = await _resume(store, runs, session_id, user_id)
    assert resumed is not None
    return resumed


@router.post(
    "/sessions/{session_id}/approvals/{tool_use_id}/deny",
    status_code=status.HTTP_202_ACCEPTED,
)
async def deny_tool(
    session_id: str,
    tool_use_id: str,
    store: StoreDep,
    runs: RunsDep,
    user_id: UserDep,
) -> RunStartedOut:
    try:
        await runs.deny_routed(store, session_id, tool_use_id, user_id=user_id)
    except (ValueError, StorageError) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    resumed = await _resume(store, runs, session_id, user_id)
    assert resumed is not None
    return resumed


@router.post(
    "/sessions/{session_id}/approvals/approve-all",
    status_code=status.HTTP_202_ACCEPTED,
)
async def approve_all_tools(
    session_id: str, store: StoreDep, runs: RunsDep, user_id: UserDep
) -> RunStartedOut:
    """**一次性批准全部**待审批工具。

    一条 assistant 里可能同时挂起多个破坏性工具（如 `bash` + `write`），
    逐个点很痛。这里按顺序全部批准，然后**只 resume 一次**。
    """
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"session not found: {session_id}")
    targets = [p.tool_use_id for p in snapshot.pending_approval]
    failures: list[str] = []
    for tool_use_id in targets:
        try:
            await runs.approve_routed(
                store, session_id, tool_use_id, None, user_id=user_id, require_waiting=False
            )
        except (ValueError, StorageError) as exc:
            failures.append(f"{tool_use_id}: {exc}")
    if targets and len(failures) == len(targets):
        raise HTTPException(status.HTTP_409_CONFLICT, "; ".join(failures))
    resumed = await _resume(store, runs, session_id, user_id)
    assert resumed is not None
    return resumed


@router.post(
    "/sessions/{session_id}/approvals/deny-all",
    status_code=status.HTTP_202_ACCEPTED,
)
async def deny_all_tools(
    session_id: str, store: StoreDep, runs: RunsDep, user_id: UserDep
) -> RunStartedOut:
    """**一次性拒绝全部**待审批工具。"""
    snapshot = await store.load(session_id, user_id=user_id)
    if snapshot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"session not found: {session_id}")
    targets = [p.tool_use_id for p in snapshot.pending_approval]
    failures: list[str] = []
    for tool_use_id in targets:
        try:
            await runs.deny_routed(
                store, session_id, tool_use_id, user_id=user_id, require_waiting=False
            )
        except (ValueError, StorageError) as exc:
            failures.append(f"{tool_use_id}: {exc}")
    if targets and len(failures) == len(targets):
        raise HTTPException(status.HTTP_409_CONFLICT, "; ".join(failures))
    resumed = await _resume(store, runs, session_id, user_id)
    assert resumed is not None
    return resumed


__all__ = ["router", "SessionStatus"]
